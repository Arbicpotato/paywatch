'use strict';
/* PayWatch frontend, part 1: helpers, API client, state, theme, toasts, palette, navigation. No build step. */

const $ = (s, r = document) => r.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const R = (n) => '₹' + Number(n || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 });
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

const RANK = { uploader: 0, reviewer: 1, admin: 2 };
const atLeast = (role) => user && RANK[user.role] >= RANK[role];
const PAGES = [
  ['dashboard', 'Dashboard', 'uploader'], ['invoices', 'Invoices', 'uploader'], ['review', 'Review', 'reviewer'],
  ['health', 'Health', 'reviewer'], ['upload', 'Upload', 'uploader'], ['vendors', 'Vendors', 'reviewer'],
  ['jobs', 'Failed jobs', 'reviewer'], ['audit', 'Audit log', 'reviewer'], ['settings', 'Settings', 'uploader'],
];

let user = null;       // the signed-in person, or null
let config = {};       // /auth/config: google_client_id, allow_signup, demo_accounts
const S = { q: '', status: 'all', sort: 'received:desc', page: 1, sel: null, aq: '', editing: false, upload: null, am: 'in' };

/* ---------------------------------------------------------------- API */
class ApiError extends Error { constructor(msg, status) { super(msg); this.status = status; } }

async function api(path, opt = {}) {
  const o = { method: opt.method || 'GET', credentials: 'same-origin', headers: {} };
  if (opt.json !== undefined) { o.body = JSON.stringify(opt.json); o.headers['Content-Type'] = 'application/json'; }
  if (opt.form) o.body = opt.form;
  let r;
  try { r = await fetch(path, o); } catch (e) { throw new ApiError('Cannot reach the server. Is it running?', 0); }
  const txt = await r.text();
  let data = null;
  try { data = txt ? JSON.parse(txt) : null; } catch (e) { /* not JSON */ }
  if (!r.ok) {
    if (r.status === 401 && user && !opt.quiet) { user = null; boot(); }
    let msg = data && data.detail;
    if (Array.isArray(msg)) msg = msg.map((m) => m.msg).join('; ');
    throw new ApiError(msg || 'Request failed (' + r.status + ')', r.status);
  }
  return data;
}

/* ---------------------------------------------------------------- formatting */
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function fmtDate(d) {
  if (!d) return '–';
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d);
  return m ? `${+m[3]} ${MONTHS[+m[2] - 1]} ${m[1]}` : esc(d);
}
function fmtTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(d) ? esc(iso) : d.toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' });
}
function fmtSecs(s) {
  if (s == null) return '–';
  if (s < 90) return Math.round(s) + ' s';
  return Math.round(s / 60) + ' min';
}
const STATUS = { approved: 'Approved', flagged: 'Flagged', review: 'Needs review', rejected: 'Rejected', queued: 'Reading', processing: 'Reading' };
const chip = (s) => `<span class="chip c-${s === 'queued' || s === 'processing' ? 'reading' : esc(s)}">${esc(STATUS[s] || s)}</span>`;
const trustChip = (t) => `<span class="chip ${t > 85 ? 'c-approved' : t > 70 ? 'c-review' : 'c-rejected'}">${esc(t)}</span>`;
const dupBadge = (x) => (x.duplicate ? `<span class="badge">Repeat${x.dup_level ? ' · ' + esc(x.dup_level) : ''}</span>` : '');
const LEVEL = { exact: 'Exact', 're-sent': 'Re-sent', sneaky: 'Sneaky' };

/* ---------------------------------------------------------------- theme, logos, toasts */
function logoSet() {
  const dark = document.documentElement.dataset.theme === 'dark';
  document.querySelectorAll('img[data-lg]').forEach((i) => {
    i.src = (i.dataset.lg === 'dark' || (dark && i.dataset.lg !== 'light')) ? 'assets/LGD.png' : 'assets/LGL.png';
  });
  document.documentElement.style.setProperty('--lg', `url(assets/${dark ? 'LGD' : 'LGL'}.png)`);
}
function toggleTheme() {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('pw-theme', next); } catch (e) { /* storage blocked: fine */ }
  logoSet();
}
function toast(msg, bad) {
  document.querySelectorAll('.toast').forEach((t) => t.remove());
  const t = document.createElement('div');
  t.className = 'toast'; t.setAttribute('role', 'status'); t.textContent = msg;
  if (bad) t.style.background = 'var(--bad)';
  document.body.appendChild(t);
  setTimeout(() => t.remove(), bad ? 6000 : 3800);
}

/* cursor lighting: a soft spot under the pointer on every card and tile (off for reduced motion and touch) */
if (!reduceMotion) {
  document.addEventListener('mousemove', (e) => {
    const el = e.target.closest && e.target.closest('.card,.tile');
    if (!el) return;
    const b = el.getBoundingClientRect();
    el.style.setProperty('--mx', e.clientX - b.left + 'px');
    el.style.setProperty('--my', e.clientY - b.top + 'px');
  }, { passive: true });
}

/* numbers count up from the last value shown, so live updates tick instead of restarting from zero */
const lastNums = {};
function fmtNum(v, f) {
  if (f === 'inr') return R(Math.round(v));
  if (f === 'pct') return Math.round(v) + '%';
  if (f === 'd1') return v.toFixed(1);
  if (f === 'd2') return v.toFixed(2);
  return Math.round(v).toLocaleString('en-IN');
}
function animateNums(root = document) {
  root.querySelectorAll('[data-n]').forEach((el) => {
    const to = +el.dataset.n, f = el.dataset.f, key = el.dataset.k || el.dataset.f;
    const from = lastNums[key] ?? 0;
    lastNums[key] = to;
    if (reduceMotion || from === to) { el.textContent = fmtNum(to, f); return; }
    const t0 = performance.now(), dur = 600;
    const step = (t) => {
      const p = Math.min(1, (t - t0) / dur);
      el.textContent = fmtNum(from + (to - from) * (1 - Math.pow(1 - p, 3)), f);
      if (p < 1 && el.isConnected) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}
const num = (v, f, k) => `<b data-n="${+v || 0}" data-f="${f}" data-k="${k}">${fmtNum(+v || 0, f)}</b>`;

/* ---------------------------------------------------------------- navigation and rendering */
function parseRoute() {
  const h = (location.hash || '#dashboard').slice(1);
  const m = /^(inv|vendor)-(\d+)$/.exec(h);
  if (m) return { page: m[1] === 'inv' ? 'invoices' : 'vendors', id: +m[2], hash: h };
  return { page: PAGES.some((p) => p[0] === h) ? h : 'dashboard', id: null, hash: h };
}
const go = (hash) => { if (location.hash === '#' + hash) render(); else location.hash = hash; };

function buildNav() {
  const r = parseRoute();
  $('#nav').innerHTML = `<div class="logo"><img data-lg="dark" alt="PayWatch" src="assets/LGD.png" style="width:150px"></div>
  <div class="who"><b>${esc(user.name)}</b>${esc(user.role)}<br><button class="nb" data-act="signout" type="button">Sign out</button></div>
  ${PAGES.filter((p) => atLeast(p[2])).map((p) => `<a href="#${p[0]}" data-r="${p[0]}" class="${r.page === p[0] ? 'on' : ''}">${p[1]}${p[0] === 'review' ? ' <span class="cnt" id="rc">0</span>' : ''}</a>`).join('')}`;
  logoSet();
}
function markNav() {
  const r = parseRoute();
  document.querySelectorAll('nav a').forEach((a) => a.classList.toggle('on', a.dataset.r === r.page));
}

let renderTok = 0;
async function render(opts = {}) {
  if (!user) return;
  const tok = ++renderTok;
  const r = parseRoute();
  const main = $('#m');
  let html;
  try {
    const need = PAGES.find((p) => p[0] === r.page);
    if (need && !atLeast(need[2])) html = `<h1>No access</h1><div class="card"><p class="sub">Your role (${esc(user.role)}) cannot open this page. Ask an admin to change your role in Settings.</p></div>`;
    else html = await VIEWS[r.page](r);
  } catch (e) {
    html = `<h1>Something went wrong</h1><div class="card"><p class="err">${esc(e.message)}</p><button class="p" data-act="retry-render">Try again</button></div>`;
  }
  if (tok !== renderTok) return; // a newer render started while this one was loading
  main.innerHTML = html;
  markNav();
  if (opts.anim && !reduceMotion) { main.classList.remove('sw'); void main.offsetWidth; main.classList.add('sw'); }
  animateNums(main);
  if (AFTER[r.page]) AFTER[r.page](r);
}

/* live updates: refresh the open page every few seconds, unless the person is typing or has something half-done */
let poller = null;
const LIVE = new Set(['dashboard', 'invoices', 'review', 'health', 'jobs']);
function startPolling() {
  clearInterval(poller);
  poller = setInterval(async () => {
    if (!user || document.hidden) return;
    refreshBadges();
    const r = parseRoute();
    const a = document.activeElement;
    const typing = a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) && $('#m').contains(a);
    const detailBusy = r.id && r.page === 'invoices' && !S.editing && window.__invStatus && /queued|processing/.test(window.__invStatus);
    if (typing || $('#cp').classList.contains('on')) return;
    if (LIVE.has(r.page) && !r.id || detailBusy) render();
  }, 2500);
}

let seen = null;
async function refreshBadges() {
  try {
    const s = await api('/stats/dashboard', { quiet: true });
    const rc = $('#rc'); if (rc) rc.textContent = s.queue_depth;
    if (seen) {
      const dn = s.invoices_received - seen.invoices_received, dr = s.repeats_caught - seen.repeats_caught;
      if (dr > 0) toast(`Repeat caught (${dr} new)`);
      else if (dn > 0) toast(`${dn} new invoice${dn > 1 ? 's' : ''} received`);
    }
    seen = s;
  } catch (e) { /* the page's own request will show any error */ }
}

/* ---------------------------------------------------------------- command palette (Ctrl or Cmd + K) */
let cpItems = [], cpIdx = 0, cpTimer = null;
async function cpBuild(q) {
  const items = [];
  PAGES.filter((p) => atLeast(p[2])).forEach((p) => items.push({ t: 'Go to ' + p[1], run: () => go(p[0]) }));
  items.push({ t: 'Switch light or dark', run: toggleTheme });
  items.push({ t: 'Sign out', run: signOut });
  if (user && user.role === 'admin') items.push({ t: 'Run simulator (5 invoices)', run: () => demo('run-simulator?count=5') });
  const ql = q.trim().toLowerCase();
  let out = items.filter((i) => !ql || i.t.toLowerCase().includes(ql));
  if (ql.length >= 2) {
    try {
      const res = await api('/invoices?page_size=6&q=' + encodeURIComponent(ql), { quiet: true });
      out = out.concat(res.items.map((i) => ({ t: `Invoice ${i.number || '#' + i.id} · ${i.vendor || 'unread'}`, s: STATUS[i.status], run: () => go('inv-' + i.id) })));
    } catch (e) { /* palette keeps working without invoice results */ }
  }
  cpItems = out; cpIdx = 0; cpDraw();
}
function cpDraw() {
  $('#cl').innerHTML = cpItems.map((i, n) => `<li class="${n === cpIdx ? 'on' : ''}" data-i="${n}">${esc(i.t)} ${i.s ? '<small>' + esc(i.s) + '</small>' : ''}</li>`).join('') || '<li><small>No matches</small></li>';
}
function cpOpen() { if (!user) return; $('#cp').classList.add('on'); const i = $('#ci'); i.value = ''; i.focus(); cpBuild(''); }
function cpClose() { $('#cp').classList.remove('on'); }
function cpRun(n) { const it = cpItems[n]; cpClose(); if (it) it.run(); }
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); $('#cp').classList.contains('on') ? cpClose() : cpOpen(); return; }
  if (!$('#cp').classList.contains('on')) return;
  if (e.key === 'Escape') cpClose();
  else if (e.key === 'ArrowDown') { e.preventDefault(); cpIdx = Math.min(cpIdx + 1, cpItems.length - 1); cpDraw(); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); cpIdx = Math.max(cpIdx - 1, 0); cpDraw(); }
  else if (e.key === 'Enter') { e.preventDefault(); cpRun(cpIdx); }
});
$('#ci').addEventListener('input', (e) => { clearTimeout(cpTimer); cpTimer = setTimeout(() => cpBuild(e.target.value), 150); });
$('#cl').addEventListener('click', (e) => { const li = e.target.closest('li[data-i]'); if (li) cpRun(+li.dataset.i); });
$('#cp').addEventListener('click', (e) => { if (e.target.id === 'cp') cpClose(); });

/* ---------------------------------------------------------------- sign out and demo actions */
async function signOut() {
  try { await api('/auth/logout', { method: 'POST', quiet: true }); } catch (e) { /* cookie is cleared client-side anyway */ }
  user = null; seen = null; S.sel = null;
  location.hash = '';
  boot();
}
async function demo(path) {
  try {
    const r = await api('/demo/' + path, { method: 'POST' });
    toast(r.note || 'Done: ' + (r.scenario || path));
    render();
  } catch (e) { toast(e.message, true); }
}

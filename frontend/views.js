'use strict';
/* PayWatch frontend, part 2: one function per page. Each returns HTML; AFTER[page] runs once it is on screen. */

const VIEWS = {};
const AFTER = {};
const SRC = { upload: 'Upload', email: 'Email', whatsapp: 'WhatsApp', folder: 'Folder', simulator: 'Simulator' };
const FIELD_LABELS = [['vendor_name', 'Vendor'], ['invoice_number', 'Invoice no.'], ['invoice_date', 'Date'], ['due_date', 'Due date'],
  ['gstin', 'GSTIN'], ['po_number', 'PO number'], ['bank_account', 'Bank account'], ['currency', 'Currency'],
  ['subtotal', 'Subtotal'], ['cgst', 'CGST'], ['sgst', 'SGST'], ['igst', 'IGST'], ['total', 'Total']];
const NUMERIC = new Set(['subtotal', 'cgst', 'sgst', 'igst', 'total']);
const ACTION_NAMES = {
  'invoice.received': 'Received', 'invoice.extracted': 'Read by the extractor', 'invoice.validated': 'Checked',
  'invoice.duplicate_check': 'Repeat check', 'invoice.routed': 'Routed', 'invoice.processed': 'Finished processing',
  'invoice.fields_edited': 'Fields edited', 'invoice.exact_repeat': 'Exact repeat stopped', 'review.approved': 'Approved',
  'review.rejected_repeat': 'Rejected as a repeat', 'review.marked_different': 'Marked as different',
  'job.failed_attempt': 'Attempt failed', 'job.dead_letter': 'Moved to failed jobs', 'job.retried': 'Retried',
};

const rows = (list) => `<div class="tw"><table><tr><th>Vendor</th><th>Invoice no.</th><th>Date</th><th>Amount</th><th>Source</th><th>Status</th></tr>
${list.map((x) => `<tr class="k" data-act="open-inv" data-id="${x.id}"><td>${esc(x.vendor) || '<span class="sub">Reading…</span>'}</td><td>${esc(x.number)}</td><td>${fmtDate(x.date)}</td><td>${x.amount ? R(x.amount) : '–'}</td><td>${esc(SRC[x.source] || x.source)}</td><td>${chip(x.status)}${dupBadge(x)}</td></tr>`).join('')}</table></div>`;

function tog(on, id, label) { return `<span class="tog ${on ? 'on' : ''}" id="${id}" role="switch" aria-checked="${!!on}" tabindex="0" data-act="tog"><i></i>${esc(label)}</span>`; }

/* ---------------------------------------------------------------- dashboard */
VIEWS.dashboard = async () => {
  const reqs = [api('/stats/dashboard'), api('/invoices?page_size=6&sort=received:desc')];
  if (atLeast('reviewer')) reqs.push(api('/health/pipeline').catch(() => null));
  const [s, list, h] = await Promise.all(reqs);
  const wk = s.weekly || [], mx = Math.max(1, ...wk.map((w) => w.count));
  const ph = h ? { green: ['Healthy', 'gd'], amber: ['Slowing', 'bd'], red: ['Degraded', 'bd'] }[h.overall] : null;
  return `<div class="row"><div><h1>Dashboard</h1><p class="sub">Every invoice, one place. Repeats are held before they reach payment.</p></div></div>
  <div class="tiles" style="grid-template-columns:repeat(4,1fr)">
    <div class="tile hero t2"><span>Kept from being paid twice</span>${num(s.money_kept_from_double_payment, 'inr', 'kept')}</div>
    <div class="tile"><span>Invoices received</span>${num(s.invoices_received, 'int', 'recv')}</div>
    <div class="tile"><span>Repeats caught</span>${num(s.repeats_caught, 'int', 'rep')}</div>
    <div class="tile ${atLeast('reviewer') ? 'lk' : ''}" ${atLeast('reviewer') ? 'data-act="nav" data-to="review"' : ''}>${s.queue_depth ? '<i class="pls"></i>' : ''}<span>Waiting for a person</span>${num(s.queue_depth, 'int', 'wait')}</div>
    <div class="tile"><span>Cleared without a human</span>${num(s.cleared_without_human_pct, 'pct', 'auto')}</div>
    ${ph ? `<div class="tile lk" data-act="nav" data-to="health"><span>Pipeline</span><b style="font-size:20px">${ph[0]}</b><i class="dt ${ph[1]}"></i></div>` : `<div class="tile"><span>Still being read</span>${num(s.jobs_in_flight, 'int', 'fl')}</div>`}
    <div class="tile t2"><span>Invoices this week</span><div class="spark">${wk.map((w, i) => `<u title="${esc(w.day)}: ${w.count}" style="height:${Math.max(4, Math.round(w.count / mx * 100))}%" ${i === wk.length - 1 ? 'class="now"' : ''}></u>`).join('')}</div></div>
    <div class="tile"><span>Average time per invoice</span>${num(s.avg_processing_seconds, 'd1', 'avg')}<span>seconds</span></div>
    <div class="tile"><span>Throughput per minute</span>${num(s.throughput_per_minute, 'd1', 'tpm')}</div>
    <div class="tile"><span>Human override rate</span>${num((s.human_override_rate || 0) * 100, 'pct', 'ovr')}</div>
    <div class="tile"><span>Minutes saved (estimate)</span>${num(Math.max(0, s.minutes_saved), 'int', 'min')}<span>at ${s.manual_baseline_minutes_per_invoice} min per invoice by hand</span></div>
  </div>
  <div class="row" style="margin:16px 0">${user.role === 'admin' ? '<button class="p" data-act="demo" data-p="run-simulator?count=5">Run simulator (5 invoices)</button>' : ''}<button data-act="nav" data-to="upload">Upload invoices</button></div>
  <div class="card"><h2>Latest invoices</h2>${list.items.length ? rows(list.items) : '<p class="sub">Nothing yet. Upload a file' + (user.role === 'admin' ? ' or run the simulator' : '') + ' to see the pipeline work.</p>'}</div>`;
};

/* ---------------------------------------------------------------- invoices: list and detail */
const SORTS = [['received:desc', 'Newest first'], ['received:asc', 'Oldest first'], ['amount:desc', 'Amount, high to low'], ['amount:asc', 'Amount, low to high'], ['vendor:asc', 'Vendor A to Z'], ['date:desc', 'Invoice date']];
VIEWS.invoices = async (r) => (r.id ? invoiceDetail(r.id) : invoiceList());

async function invoiceList() {
  const qs = `page=${S.page}&page_size=15&sort=${encodeURIComponent(S.sort)}` + (S.status !== 'all' ? '&status=' + S.status : '') + (S.q ? '&q=' + encodeURIComponent(S.q) : '');
  const res = await api('/invoices?' + qs);
  const pages = Math.max(1, Math.ceil(res.total / res.page_size));
  return `<h1>Invoices</h1><p class="sub">Search and filter every invoice. Open one to see how it was checked.</p>
  <div class="row"><input class="in" id="qs" data-bind="q" placeholder="Search vendor or invoice number" value="${esc(S.q)}" aria-label="Search invoices">
  <select class="sel" data-bind="sort" aria-label="Sort">${SORTS.map((o) => `<option value="${o[0]}" ${S.sort === o[0] ? 'selected' : ''}>${o[1]}</option>`).join('')}</select></div>
  <div class="f">${['all', 'approved', 'flagged', 'review', 'rejected'].map((k) => `<button data-act="filter" data-k="${k}" class="${S.status === k ? 'on' : ''}">${k === 'all' ? 'All' : STATUS[k]}</button>`).join('')}</div>
  <div class="card">${res.items.length ? rows(res.items) : '<p class="sub">No invoices match. Clear the search or pick another filter.</p>'}</div>
  <div class="pg"><span>${res.total} invoice${res.total === 1 ? '' : 's'} · page ${res.page} of ${pages}</span><button data-act="page" data-d="-1" ${res.page <= 1 ? 'disabled' : ''}>Previous</button><button data-act="page" data-d="1" ${res.page >= pages ? 'disabled' : ''}>Next</button></div>`;
}
AFTER.invoices = (r) => {
  if (!r.id && S.refocus) { const i = $('#qs'); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } S.refocus = false; }
};

function tlText(e) {
  const d = e.detail || {};
  switch (e.action) {
    case 'invoice.received': return `via ${SRC[d.source] || d.source}${d.filename ? ', file ' + d.filename : ''}`;
    case 'invoice.extracted': return `${d.provider} reader, confidence ${Math.round((d.confidence || 0) * 100)}%`;
    case 'invoice.validated': return d.failed && d.failed.length ? 'Failed: ' + d.failed.join('; ') : 'All checks passed';
    case 'invoice.duplicate_check': return d.level ? `${LEVEL[d.level] || d.level} repeat of #${d.match}, score ${d.score}. ${(d.reasons || []).join('. ')}` : 'No earlier invoice matches';
    case 'invoice.routed': return `${STATUS[d.status] || d.status}. ${d.why || ''}`;
    case 'invoice.processed': return `${d.ms ? (d.ms / 1000).toFixed(1) + ' s' : ''}`;
    case 'invoice.fields_edited': return Object.keys(d).map((k) => `${k}: ${d[k].from} → ${d[k].to}`).join('; ');
    case 'job.failed_attempt': return `attempt ${d.attempt}: ${d.error || ''}`;
    case 'job.dead_letter': return `after ${d.attempts} tries: ${d.error || ''}`;
    default: return d.previous_why ? d.previous_why : '';
  }
}

async function invoiceDetail(id) {
  const d = await api('/invoices/' + id);
  window.__invStatus = d.status;
  const canEdit = atLeast('reviewer') && d.status !== 'approved' && d.status !== 'rejected';  // decided invoices are locked
  const decidable = canEdit && (d.status === 'flagged' || d.status === 'review');
  const preview = d.content_type && d.content_type.startsWith('image/') ? `<img src="${esc(d.file_url)}" alt="Original invoice">` : `<iframe src="${esc(d.file_url)}" title="Original invoice"></iframe>`;
  const fields = FIELD_LABELS.map(([k, label]) => {
    const f = d.fields[k] || { value: '', confidence: 0 };
    const val = NUMERIC.has(k) ? (f.value ? Number(f.value).toFixed(2) : '') : f.value;
    const pct = Math.round((f.confidence || 0) * 100);
    const body = S.editing && canEdit ? `<input class="in" data-field="${k}" data-orig="${esc(val)}" value="${esc(val)}" aria-label="${esc(label)}">` : `<b>${esc(val) || '<span class="sub">not found</span>'}</b>`;
    return `<div class="kv ed"><span>${label}</span><div>${body}${f.low && !S.editing ? ' <span class="badge">check</span>' : ''}<div class="bar ${f.low ? 'lo' : ''}" style="margin-top:4px"><u style="width:${pct}%"></u></div></div><span class="pct">${pct}%</span></div>`;
  }).join('');
  return `<button class="back" data-act="nav" data-to="invoices">Back to invoices</button>
  <div class="row"><h1>${esc(d.number) || 'Invoice #' + d.id}</h1>${chip(d.status)}${dupBadge(d)}</div>
  <p class="sub">${esc(d.vendor) || 'Vendor not read yet'}, received by ${esc((SRC[d.source] || d.source).toLowerCase())}${d.extractor ? ' · read by ' + esc(d.extractor) : ''}${d.processing_ms ? ' · ' + (d.processing_ms / 1000).toFixed(1) + ' s' : ''}</p>
  ${d.status === 'queued' || d.status === 'processing' ? '<div class="why"><b>Being read</b><br>This invoice is in the queue. The page updates by itself.</div>' : ''}
  ${d.why ? `<div class="why"><b>Why was this flagged?</b><br>${esc(d.why)}</div>` : ''}
  ${decidable ? `<div class="row" style="margin:12px 0"><button class="p" data-act="decide" data-id="${d.id}" data-do="approve">Approve</button><button class="d" data-act="decide" data-id="${d.id}" data-do="reject-repeat">Reject as repeat</button><button data-act="decide" data-id="${d.id}" data-do="mark-different">Mark as different</button></div>` : ''}
  <div class="grid2"><div><div class="preview">${preview}</div><p class="sub" style="margin-top:6px">${esc(d.filename)}</p></div>
  <div class="card"><div class="row"><h2 style="margin:0">Extracted fields</h2><span class="sp"></span>${canEdit ? (S.editing ? `<button class="p" data-act="save-fields" data-id="${d.id}">Save</button><button data-act="edit" data-on="0">Cancel</button>` : '<button data-act="edit" data-on="1">Edit fields</button>') : ''}</div>${fields}</div></div>
  <div class="grid2" style="margin-top:14px"><div class="card"><h2>Validation checklist</h2><ul class="checks">${d.checks.map((c) => `<li>${c.ok ? '<span class="ok">✓</span>' : '<span class="no">✗</span>'} <b>${esc(c.name)}</b><br><span class="sub" style="margin:0">${esc(c.message)}</span></li>`).join('') || '<li class="sub">Not checked yet.</li>'}</ul>
  ${d.flags.length ? `<h2 style="margin-top:14px">Flags</h2><ul class="checks">${d.flags.map((f) => `<li><span class="${f.severity === 'high' ? 'no' : ''}">●</span> ${esc(f.message)}</li>`).join('')}</ul>` : ''}</div>
  <div class="card"><h2>Audit timeline</h2><ul class="tl">${d.timeline.map((e) => `<li><b>${esc(ACTION_NAMES[e.action] || e.action)}</b> <span class="mut">${fmtTime(e.ts)} · ${esc(e.actor)}</span><br>${esc(tlText(e))}</li>`).join('') || '<li>No events yet.</li>'}</ul><p class="sub mono" style="margin:8px 0 0">trace ${esc(d.trace_id) || '–'}</p></div></div>
  ${d.original ? `<div class="card" style="margin-top:14px"><h2>Suspected original</h2><p class="sub">Invoice <a href="#inv-${d.original.id}">${esc(d.original.number)}</a> from ${esc(d.original.vendor)}, ${R(d.original.amount)}, ${fmtDate(d.original.date)}. Match score ${d.dup_score}%.</p></div>` : ''}`;
}

/* ---------------------------------------------------------------- review queue */
VIEWS.review = async () => {
  const q = await api('/review');
  if (!q.items.length) return '<h1>Review queue</h1><div class="card"><p class="sub">Nothing to review. New flagged invoices will appear here.</p></div>';
  let sel = q.items.find((x) => x.id === S.sel) || q.items[0];
  S.sel = sel.id;
  const o = sel.original;
  const diff = o ? `<div class="dif"><span class="h"></span><span class="h">This invoice</span><span class="h">Earlier invoice</span>${sel.diff.map((r) => {
    const fmt = (v) => (typeof v === 'number' ? R(v) : esc(v) || '–');
    return `<span class="h">${esc(r.field.replace('_', ' '))}</span><span>${r.different ? `<span class="x">${fmt(r.this)}</span>` : fmt(r.this)}</span><span>${fmt(r.earlier)}</span>`;
  }).join('')}</div>` : '<p class="sub">No earlier invoice to compare with.</p>';
  return `<h1>Review queue</h1><p class="sub">Only invoices that need a person. Decide with one click.</p>
  <div class="q"><div class="card" style="padding:0">${q.items.map((x) => `<div class="li ${x.id === sel.id ? 'on' : ''}" data-act="pick" data-id="${x.id}"><b>${esc(x.number) || '#' + x.id}</b><span class="sub" style="margin:0">${esc(x.vendor)} · ${R(x.amount)}</span></div>`).join('')}</div>
  <div class="card"><div class="row"><h2 style="margin:0">${esc(sel.number) || '#' + sel.id}</h2>${chip(sel.status)}${dupBadge(sel)}<span class="sp"></span><button data-act="nav-inv" data-id="${sel.id}">Open full detail</button></div>
  <div class="why"><b>Why was this flagged?</b><br>${esc(sel.why) || 'Needs a person to look.'}</div>
  ${sel.checks_failed.length ? `<ul class="checks">${sel.checks_failed.map((c) => `<li><span class="no">✗</span> ${esc(c.message)}</li>`).join('')}</ul>` : ''}
  ${diff}
  <div class="row" style="margin-top:16px"><button class="p" data-act="decide" data-id="${sel.id}" data-do="approve">Approve</button><button class="d" data-act="decide" data-id="${sel.id}" data-do="reject-repeat">Reject as repeat</button><button data-act="decide" data-id="${sel.id}" data-do="mark-different">Mark as different</button></div></div></div>`;
};

/* ---------------------------------------------------------------- health and incidents */
VIEWS.health = async () => {
  const h = await api('/health/pipeline');
  const open = h.incidents.filter((i) => i.status === 'open'), done = h.incidents.filter((i) => i.status !== 'open');
  const label = { green: 'Everything is running normally.', amber: 'Something is slowing down. Keep an eye on it.', red: 'Something is broken. See the incident below.' }[h.overall];
  const inc = (i) => `<div class="inc ${i.status === 'recovered' ? 'done' : ''}"><h3>${esc(i.title)}</h3><p style="margin:0 0 6px">${esc(i.explanation)}</p>
    <ul>${i.hypotheses.map((x) => `<li>${esc(x.cause)} <span class="pct">(${Math.round(x.confidence * 100)}%)</span></li>`).join('')}</ul>
    <details><summary>Evidence (${i.evidence.length})</summary>${i.evidence.map((e) => `<div><code>${esc(e)}</code></div>`).join('')}</details>
    <div class="sub" style="margin:6px 0">Alerted <b>${esc(i.owner) || 'nobody'}</b> (${esc(i.alerted_via)}) · diagnosed in ${fmtSecs(i.seconds_to_diagnose)} vs about ${fmtSecs(i.manual_baseline_seconds)} by hand · ${fmtTime(i.opened_at)}</div>
    ${i.status === 'open' ? `<button class="p" data-act="recover" data-id="${i.id}">Recover</button>` : '<span class="ok">Recovered</span>'}</div>`;
  const t = h.time_to_diagnosis;
  return `<h1>Health</h1><p class="sub">The pipeline watches itself and says what broke, in plain words.</p>
  <div class="banner ${h.overall}">${label}</div>
  <div class="stats">${h.cards.map((c) => `<div class="card stat ${c.status}"><b>${esc(c.value)}</b><span>${esc(c.label)}</span></div>`).join('')}</div>
  ${t.average_seconds != null ? `<p class="sub">Average time to diagnosis: <b>${fmtSecs(t.average_seconds)}</b> compared with about ${fmtSecs(t.manual_baseline_seconds)} to find the cause by hand.</p>` : ''}
  ${open.map(inc).join('')}${!open.length ? '<div class="card"><p class="sub">No open incidents.</p></div>' : ''}
  ${done.length ? `<h2 style="margin-top:18px">Earlier incidents</h2>${done.slice(0, 5).map(inc).join('')}` : ''}
  ${user.role === 'admin' ? `<div class="card" style="margin-top:14px"><h2>Demo controls</h2><div class="row"><button data-act="demo" data-p="duplicate-burst">Send duplicate burst</button><button data-act="demo" data-p="break-extractor">Break extractor</button><button data-act="demo" data-p="format-change">Change a vendor's format</button><button data-act="demo" data-p="kill-worker">Kill worker</button><button class="p" data-act="demo" data-p="run-simulator?count=10">Run simulator (10)</button></div><p class="sub" style="margin-top:8px">Staged failures for the demo. Press Recover on the incident afterwards.</p></div>` : ''}`;
};

/* ---------------------------------------------------------------- upload */
VIEWS.upload = async () => {
  const recent = await api('/invoices?page_size=5&sort=received:desc');
  const u = S.upload;
  const res = u ? `<div class="card" style="margin-bottom:14px"><h2>Last upload: ${u.queued} queued, ${u.exact_repeats} exact repeat${u.exact_repeats === 1 ? '' : 's'} stopped, ${u.rejected} rejected</h2>
    <div class="tw"><table><tr><th>File</th><th>Result</th></tr>${u.results.map((r) => `<tr><td>${esc(r.filename)}</td><td>${r.status === 'queued' ? '<span class="chip c-reading">Queued</span>' : r.status === 'exact_repeat' ? `<span class="chip c-flagged">Exact repeat of #${r.invoice_id}</span>` : `<span class="chip c-rejected">Rejected</span> ${esc(r.reason)}`}</td></tr>`).join('')}</table></div></div>` : '';
  return `<h1>Upload invoices</h1><p class="sub">Drop PDFs, photos or a ZIP. Each file is fingerprinted, read and checked like any other invoice.</p>
  <div class="dz" id="dz">Drag files here, or <button id="pk" type="button">choose files</button><input type="file" id="fi" multiple accept=".pdf,.png,.jpg,.jpeg,.zip" hidden></div>
  <p class="sub" style="margin-top:8px">PDF, PNG, JPEG or ZIP, up to 10 MB per invoice.</p>${res}
  <div class="card" style="margin-top:14px"><h2>Recent invoices</h2>${recent.items.length ? rows(recent.items) : '<p class="sub">Nothing uploaded yet.</p>'}</div>`;
};
async function uploadFiles(files) {
  const fd = new FormData();
  let n = 0;
  for (const f of files) {
    const ext = f.name.split('.').pop().toLowerCase();
    if (!['pdf', 'png', 'jpg', 'jpeg', 'zip'].includes(ext)) { toast('Skipped ' + f.name + ': unsupported file type', true); continue; }
    if (ext !== 'zip' && f.size > 10 * 1024 * 1024) { toast('Skipped ' + f.name + ': larger than 10 MB', true); continue; }
    fd.append('files', f, f.name); n++;
  }
  if (!n) return;
  toast('Uploading ' + n + ' file' + (n > 1 ? 's' : '') + '…');
  try { S.upload = await api('/invoices/upload', { method: 'POST', form: fd }); toast('Upload finished'); } catch (e) { toast(e.message, true); }
  render();
}
AFTER.upload = () => {
  const dz = $('#dz'), fi = $('#fi');
  if (!dz) return;
  $('#pk').onclick = () => fi.click();
  fi.onchange = () => uploadFiles(fi.files);
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add('hv'); };
  dz.ondragleave = () => dz.classList.remove('hv');
  dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove('hv'); uploadFiles(e.dataTransfer.files); };
};

/* ---------------------------------------------------------------- vendors */
VIEWS.vendors = async (r) => {
  if (r.id) {
    const v = await api('/vendors/' + r.id);
    return `<button class="back" data-act="nav" data-to="vendors">Back to vendors</button><h1>${esc(v.name)}</h1>
    <p class="sub">Vendor since ${fmtDate(v.since)} · trust score ${trustChip(v.trust_score)} · GSTIN ${esc(v.gstin) || 'unknown'} · bank ${esc(v.bank) || 'unknown'}</p>
    ${v.bank_changes.map((c) => `<div class="why" style="border-color:var(--bad);background:var(--badbg)"><b style="color:var(--bad)">Bank details changed</b><br>${esc(c.from)} became ${esc(c.to)} on invoice #${c.invoice_id} (${fmtTime(c.at)}). Hold payment until a second person confirms by phone.</div>`).join('')}
    <div class="card"><h2>Invoice history</h2>${v.invoices.length ? `<div class="tw"><table><tr><th>Invoice no.</th><th>Date</th><th>Amount</th><th>Status</th></tr>${v.invoices.map((i) => `<tr class="k" data-act="open-inv" data-id="${i.id}"><td>${esc(i.number)}</td><td>${fmtDate(i.date)}</td><td>${R(i.amount)}</td><td>${chip(i.status)}${i.dup_level ? '<span class="badge">' + esc(LEVEL[i.dup_level] || i.dup_level) + '</span>' : ''}</td></tr>`).join('')}</table></div>` : '<p class="sub">No invoices yet.</p>'}</div>`;
  }
  const v = await api('/vendors');
  return `<h1>Vendors</h1><p class="sub">Trust scores come from history: repeats, bank changes and unusual amounts. Open a vendor for details.</p>
  <div class="card">${v.items.length ? `<div class="tw"><table><tr><th>Vendor</th><th>Invoices</th><th>Repeats</th><th>Trust</th></tr>${v.items.map((x) => `<tr class="k" data-act="open-vendor" data-id="${x.id}"><td>${esc(x.name)}</td><td>${x.invoices}</td><td>${x.repeats}</td><td>${trustChip(x.trust_score)}</td></tr>`).join('')}</table></div>` : '<p class="sub">Vendors appear as invoices are read.</p>'}</div>`;
};

/* ---------------------------------------------------------------- failed jobs */
VIEWS.jobs = async () => {
  const j = await api('/jobs/failed');
  return `<h1>Failed jobs</h1><p class="sub">Jobs that kept failing after retries wait here. Nothing is lost: the invoice is already in the review queue for a person.</p>
  <div class="row" style="margin-bottom:14px"><button class="p" data-act="retry-all" ${j.total ? '' : 'disabled'}>Retry all</button></div>
  <div class="card">${j.total ? `<div class="tw"><table><tr><th>Job</th><th>Invoice</th><th>Why it failed</th><th>Tries</th><th>Status</th><th></th></tr>${j.items.map((x) => `<tr><td>${x.id}</td><td>${esc(x.invoice || x.filename)}</td><td>${esc(x.error)}</td><td>${x.attempts}/${x.max_attempts}</td><td>${esc(x.status)}</td><td><button data-act="retry" data-id="${x.id}">Retry</button></td></tr>`).join('')}</table></div>` : '<p class="sub">No failed jobs. Anything that fails repeatedly will wait here.</p>'}</div>`;
};

/* ---------------------------------------------------------------- audit log and Ask PayWatch */
VIEWS.audit = async () => {
  const a = await api('/audit?limit=60' + (S.aq ? '&q=' + encodeURIComponent(S.aq) : ''));
  return `<h1>Audit log</h1><p class="sub">Every action, newest first. Entries cannot be edited, and each one is chained to the one before it.</p>
  <div class="row"><input class="in" id="aq" data-bind="aq" placeholder="Search the log (actor, action, trace id)" value="${esc(S.aq)}" aria-label="Search audit log">${user.role === 'admin' ? '<button data-act="verify">Verify the chain</button>' : ''}<span class="sub" id="vres" style="margin:0"></span></div>
  <div class="card feed" style="margin-top:12px">${a.items.map((e) => `<div><em>${fmtTime(e.ts)}</em><b>${esc(ACTION_NAMES[e.action] || e.action)}</b> · ${esc(e.actor)} ${esc(e.target)} <span class="mut mono">trace ${esc(e.trace_id)}</span></div>`).join('') || '<p class="sub">Nothing matches.</p>'}</div>
  <p class="sub" style="margin-top:6px">Showing ${a.items.length} of ${a.total}.</p>
  <div class="card" style="margin-top:14px"><h2>Ask PayWatch</h2><div class="row"><input class="in" id="ak" placeholder="Which vendors did we pay twice this quarter?" style="margin:0;flex:1" aria-label="Question"><button class="p" data-act="ask">Ask</button></div><p class="sub" id="aa" style="margin-top:10px"></p></div>`;
};
AFTER.audit = () => {
  if (S.refocusAq) { const i = $('#aq'); if (i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } S.refocusAq = false; }
  const ak = $('#ak'); if (ak) ak.addEventListener('keydown', (e) => { if (e.key === 'Enter') ask(); });
};
async function ask() {
  const q = $('#ak').value.trim(); if (q.length < 2) return;
  $('#aa').textContent = 'Looking…';
  try { const r = await api('/ask', { method: 'POST', json: { question: q } }); $('#aa').textContent = r.answer; } catch (e) { $('#aa').textContent = e.message; }
}

/* ---------------------------------------------------------------- settings */
// [card title, help, [[key, label, secret?]], test button kind]
const INTEG = [
  ['Slack alerts', 'Incident alerts are posted to this Slack incoming webhook.', [['slack_webhook', 'Webhook URL (https://hooks.slack.com/...)', 1]], 'slack'],
  ['Email sending (SMTP)', 'Used to email invite links. Without it you copy the link yourself.', [['smtp_host', 'Host'], ['smtp_port', 'Port (587)'], ['smtp_user', 'User'], ['smtp_password', 'Password', 1], ['smtp_from', 'From address'], ['public_url', 'Public URL of this app (in invite links)']], 'smtp'],
  ['Mailbox (IMAP)', 'Where invoices arrive by email. Needs an app password.', [['imap_host', 'Host'], ['imap_user', 'User'], ['imap_password', 'App password', 1], ['imap_folder', 'Folder (INBOX)']]],
  ['Claude API', 'Only needed for the Claude or Auto reading models.', [['anthropic_api_key', 'API key', 1]]],
  ['WhatsApp (Twilio)', 'Auth token for the Twilio sandbox.', [['twilio_auth_token', 'Auth token', 1]]],
  ['Malware scan (ClamAV)', 'Scans uploads before they are read.', [['clamav_host', 'host:port']]],
];
const ROUTE_LABELS = { extraction_failures: 'Extraction failures', duplicate_spike: 'Repeat spikes', stuck_queue: 'Stuck queue' };
VIEWS.settings = async () => {
  const [st, users, integ] = await Promise.all([api('/settings'), user.role === 'admin' ? api('/users') : Promise.resolve(null), user.role === 'admin' ? api('/settings/integrations') : Promise.resolve(null)]);
  const s = st.settings, ad = st.can_edit, dark = document.documentElement.dataset.theme === 'dark';
  const opt = (vals, cur) => vals.map((v) => `<option value="${v}" ${String(v) === String(cur) ? 'selected' : ''}>${v}</option>`).join('');
  const limits = [...new Set([25000, 40000, 100000, 250000, Number(s.approval_limit)])].sort((a, b) => a - b);
  const conn = { mailbox: 'Mailbox', twilio: 'WhatsApp (Twilio)', slack: 'Slack alerts', claude: 'Claude API key', clamav: 'Malware scan (ClamAV)' };
  return `<h1>Settings</h1><p class="sub">${ad ? 'Account, appearance, intake, thresholds, alert routing and the reading model. Changes apply to new invoices.' : 'Your account and how the app looks. Other settings are view-only for your role.'}</p>
  <div class="grid2"><div class="card"><h2>Account</h2><p style="margin:0 0 4px"><b>${esc(user.name)}</b></p><p class="sub" style="margin:0">${esc(user.email)}</p><p class="sub" style="margin:4px 0 12px">Role: ${esc(user.role)}</p>
  <details><summary>Change password</summary><div style="margin-top:8px"><input class="in" id="cpw" type="password" placeholder="Current password" autocomplete="current-password" style="margin-bottom:8px"><input class="in" id="npw" type="password" placeholder="New password (8+ characters)" autocomplete="new-password" style="margin-bottom:8px"><button data-act="chpw">Update password</button></div></details>
  <div style="margin-top:12px"><button data-act="signout">Sign out</button></div></div>
  <div class="card"><h2>Appearance</h2>${tog(dark, 'dm', 'Night mode')}<p class="sub">Switch the whole app between day and night.</p></div></div>
  ${!ad ? '<p class="sub" style="margin-top:14px"><b>Admin only.</b> You can see these settings but only an Admin can change them.</p>' : ''}
  <div class="${ad ? '' : 'lock'}" ${ad ? '' : 'inert'}>
  <div class="grid2" style="margin-top:14px"><div class="card"><h2>Intake</h2>${tog(s.email_intake, 'et', 'Email intake')}<p class="sub">Check the mailbox every <select class="sel" id="pol">${opt([10, 15, 30, 60], s.poll_seconds)}</select> seconds</p></div>
  <div class="card"><h2>Thresholds</h2><p class="sub">Hold as a repeat at <b id="tv">${s.repeat_threshold}</b>% match or higher<br><input type="range" id="th" min="50" max="100" value="${s.repeat_threshold}"></p>
  <p class="sub">Ask a person above ₹ <select class="sel" id="es">${limits.map((v) => `<option value="${v}" ${v === Number(s.approval_limit) ? 'selected' : ''}>${v.toLocaleString('en-IN')}</option>`).join('')}</select></p></div></div>
  <div class="card" style="margin-top:14px"><h2>Alert routing</h2>${Object.keys(ROUTE_LABELS).map((k) => `<div class="row" style="margin-bottom:8px"><span style="flex:1">${ROUTE_LABELS[k]}</span><input class="in" data-route="${k}" value="${esc((s.alert_routes || {})[k] || '')}" placeholder="name@company.com or a Slack channel" style="max-width:320px"></div>`).join('')}</div>
  <div class="card" style="margin-top:14px"><h2>Reading model</h2><select class="sel" id="ex">${[['local', 'Local free model (offline)'], ['auto', 'Local first, Claude when unsure'], ['claude', 'Claude (paid)']].map((o) => `<option value="${o[0]}" ${s.extractor === o[0] ? 'selected' : ''}>${o[1]}</option>`).join('')}</select><p class="sub">Free models run on your own machine. Switching to a paid Claude model is a config change only.</p></div>
  ${ad ? '<div class="row" style="margin-top:14px"><button class="p" data-act="save-settings">Save settings</button></div>' : ''}</div>
  ${integ ? `<div class="card" style="margin-top:14px"><h2>Integrations</h2><p class="sub">Saved here, they replace the matching line in <code>.env</code>. Secrets are encrypted and never shown again. Leave a secret blank to keep it. Use Reset to fall back to <code>.env</code>.</p>
  ${INTEG.map((g) => `<h3 style="margin:16px 0 4px">${g[0]}</h3><p class="sub" style="margin:0 0 8px">${g[1]}</p>${g[2].map((f) => { const v = integ[f[0]]; return `<div class="row" style="margin-bottom:6px"><label for="i-${f[0]}" style="flex:0 0 220px">${f[1]}</label><input class="in" id="i-${f[0]}" data-int="${f[0]}" data-secret="${f[2] ? 1 : ''}" data-orig="${esc(v.value)}" type="${f[2] ? 'password' : 'text'}" autocomplete="off" value="${esc(v.value)}" placeholder="${f[2] && v.source ? 'saved, leave blank to keep' : ''}" style="flex:1"><span class="chip ${v.source ? 'c-approved' : 'c-review'}" style="min-width:84px;text-align:center">${v.source === 'app' ? 'Set here' : v.source === 'env' ? 'From .env' : 'Not set'}</span>${v.source === 'app' ? `<button data-act="int-reset" data-k="${f[0]}">Reset</button>` : ''}</div>`; }).join('')}${g[3] ? `<button data-act="int-test" data-kind="${g[3]}">Send a test</button>` : ''}`).join('')}
  <div class="row" style="margin-top:16px"><button class="p" data-act="int-save">Save integrations</button></div></div>` : `<div class="card" style="margin-top:14px"><h2>Connections</h2><p class="sub">Credentials are kept on the server and never shown here. This only shows what is set up.</p>${Object.keys(conn).map((k) => `<div class="row" style="margin-bottom:6px"><span style="flex:1">${conn[k]}</span><span class="chip ${st.connections[k] ? 'c-approved' : 'c-review'}">${st.connections[k] ? 'Connected' : 'Not set up'}</span></div>`).join('')}</div>`}
  ${users ? `<div class="card" style="margin-top:14px"><h2>Users and roles</h2><p class="sub">Uploader: upload and view invoices. Reviewer: also review, vendors, failed jobs, audit. Admin: everything, including Settings. The last admin cannot be demoted or disabled.</p>
  <div class="tw"><table><tr><th>Name</th><th>Email</th><th>Role</th><th>Active</th></tr>${users.map((u) => `<tr><td>${esc(u.name)}</td><td>${esc(u.email)}</td><td><select class="sel" data-bind="role" data-id="${u.id}">${['uploader', 'reviewer', 'admin'].map((r) => `<option ${u.role === r ? 'selected' : ''}>${r}</option>`).join('')}</select></td><td>${tog(u.is_active, 'ac' + u.id, u.is_active ? 'Active' : 'Disabled').replace('data-act="tog"', `data-act="user-active" data-id="${u.id}" data-on="${u.is_active ? 1 : 0}"`)}</td></tr>`).join('')}</table></div>
  <h2 style="margin-top:16px">Invite someone</h2><p class="sub">They get a one-time link (valid 7 days) that creates their account with the role you pick.</p>
  <div class="row" style="gap:8px"><input class="in" id="ie" type="email" placeholder="name@company.com" aria-label="Email to invite" style="flex:1"><select class="sel" id="ir" aria-label="Role">${['uploader', 'reviewer', 'admin'].map((r) => `<option>${r}</option>`).join('')}</select><button class="p" data-act="send-invite">Send invite</button></div><p class="sub" id="ires"></p></div>` : ''}`;
};

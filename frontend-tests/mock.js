// Mock of the PayWatch API with the SAME response shapes as the real backend. For testing the frontend only.
const http = require('http'), fs = require('fs'), path = require('path');
const WEB = path.join(__dirname, '..', 'frontend');
const users = [{ id: 1, name: 'Asha Rao', email: 'admin@paywatch.demo', role: 'admin', is_active: true },
  { id: 2, name: 'Priya Nair', email: 'reviewer@paywatch.demo', role: 'reviewer', is_active: true },
  { id: 3, name: 'Dev Shah', email: 'uploader@paywatch.demo', role: 'uploader', is_active: true }];
let session = null; const log = [];
const inv = (id, o) => Object.assign({ id, vendor: 'Sharma Traders', vendor_id: 1, number: 'INV-' + (1000 + id), date: '2026-11-14', amount: 48200, status: 'approved', confidence: .93, source: 'upload', duplicate: false, dup_of: null, dup_level: '', dup_score: 0, why: '', human_override: false, created_at: new Date().toISOString() }, o);
let invoices = [inv(1, {}), inv(2, { vendor: 'Gupta Steel Works', vendor_id: 2, number: 'GS/2291', amount: 126500, source: 'email' }),
  inv(3, { status: 'flagged', duplicate: true, dup_of: 1, dup_level: 're-sent', dup_score: 98, source: 'whatsapp', why: 'Re-sent repeat of invoice #1 (score 98). Normalised fields match.' }),
  inv(4, { vendor: 'Mehta Logistics', vendor_id: 3, number: 'ML-310', amount: 8400, status: 'review', confidence: .62, why: 'Tax does not add up. Low confidence: invoice_number' }),
  inv(5, { vendor: '', number: '', amount: 0, status: 'queued', confidence: 0 })];
const fields = (i) => { const f = {}; for (const k of ['vendor_name','invoice_number','invoice_date','due_date','gstin','po_number','bank_account','currency','subtotal','cgst','sgst','igst','total']) f[k] = { value: '', confidence: .9, low: false };
  f.vendor_name.value = i.vendor; f.invoice_number.value = i.number; f.invoice_date.value = i.date; f.total.value = i.amount; f.total.confidence = i.confidence < .7 ? .4 : .95; f.total.low = i.confidence < .7; f.currency.value = 'INR'; return f; };
const detail = (i) => Object.assign({}, i, { filename: 'inv_' + i.id + '.png', content_type: 'image/png', extractor: 'local', sender: 'x', fields: fields(i), line_items: [],
  checks: [{ name: 'Required fields present', ok: true, message: 'All required fields were found' }, { name: 'Subtotal plus tax equals total', ok: i.status !== 'review', message: i.status !== 'review' ? 'Totals add up' : 'Subtotal 7000.00 + tax 1080.00 = 8080.00, but total is 8400.00' }],
  flags: i.status === 'flagged' ? [{ code: 'bank_change', severity: 'high', message: 'Vendor bank account differs from the last approved invoice.' }] : [], decided_by: '', trace_id: 'abc123', processing_ms: 2100, file_url: '/invoices/' + i.id + '/file',
  original: i.dup_of ? invoices.find((x) => x.id === i.dup_of) : null,
  timeline: [{ ts: '2026-11-22T08:00:00.000Z', actor: 'upload', action: 'invoice.received', detail: { source: 'upload', filename: 'a.png' }, trace_id: 'abc123' }, { ts: '2026-11-22T08:00:02.000Z', actor: 'pipeline', action: 'invoice.routed', detail: { status: i.status, why: i.why }, trace_id: 'abc123' }] });
let incidents = [{ id: 1, kind: 'extraction_failures', status: 'open', title: 'Extraction failures jumped from 2% to 38% in the last 10 minutes', explanation: 'Extraction failures jumped. Most likely cause (84% confident): Kaveri Packaging changed its invoice format.', hypotheses: [{ cause: 'Kaveri Packaging changed its invoice format', confidence: .84 }, { cause: 'A batch of poor-quality scans', confidence: .12 }], evidence: ['2026-11-22T08:10:00Z invoice.processed #9: confidence 0.2, vendor Kaveri Packaging'], owner: 'ap-lead@company.example', alerted_via: 'app only', opened_at: new Date().toISOString(), recovered_at: null, seconds_to_diagnose: 42, manual_baseline_seconds: 1200 }];
const integ = {};
let settings = { email_intake: false, poll_seconds: 15, repeat_threshold: 80, approval_limit: 100000, confidence_floor: .8, extractor: 'local', alert_routes: { extraction_failures: 'ap-lead@company.example', duplicate_spike: 'procurement@company.example', stuck_queue: 'devops@company.example' } };
const rank = { uploader: 0, reviewer: 1, admin: 2 };
const send = (res, code, body, extra = {}) => { res.writeHead(code, Object.assign({ 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }, extra)); res.end(JSON.stringify(body)); };
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64');
const types = { '.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.png': 'image/png' };
http.createServer((req, res) => {
  const u = new URL(req.url, 'http://x'), p = u.pathname; let body = '';
  req.on('data', (c) => body += c); req.on('end', () => {
    log.push(req.method + ' ' + p);
    if (p === '/__log') return send(res, 200, log);
    if (p === '/') { res.writeHead(302, { Location: '/app/' }); return res.end(); }
    if (p.startsWith('/app')) { let f = p.replace(/^\/app\/?/, '') || 'index.html'; const fp = path.join(WEB, f); if (!fp.startsWith(WEB) || !fs.existsSync(fp)) { res.writeHead(404); return res.end('nf'); } res.writeHead(200, { 'Content-Type': types[path.extname(fp)] || 'text/plain', 'Cache-Control': 'no-store' }); return res.end(fs.readFileSync(fp)); }
    let j = {}; try { j = body && body[0] === '{' ? JSON.parse(body) : {}; } catch (e) {}
    if (p === '/auth/config') return send(res, 200, { google_client_id: null, allow_signup: true, demo_accounts: true });
    if (p === '/auth/login') { const x = users.find((q) => q.email === j.email); if (!x || j.password !== 'demo-pass-1234') return send(res, 401, { detail: 'Invalid email or password, or the account is temporarily locked' }); session = x; return send(res, 200, x, { 'Set-Cookie': 'pw=1; Path=/; HttpOnly' }); }
    if (p === '/auth/signup') { session = { id: 9, name: j.name, email: j.email, role: 'uploader', is_active: true }; return send(res, 201, session); }
    if (p === '/auth/logout') { session = null; return send(res, 200, { ok: true }); }
    if (!session) return send(res, 401, { detail: 'Not signed in' });
    const need = (r) => rank[session.role] >= rank[r] ? true : (send(res, 403, { detail: 'Your role cannot do this' }), false);
    if (p === '/auth/me') return send(res, 200, session);
    if (p === '/stats/dashboard') return send(res, 200, { invoices_received: 12, invoices_stored: 11, processed: 10, repeats_caught: 3, exact_repeats_blocked_at_upload: 1, money_kept_from_double_payment: 174700, avg_processing_seconds: 2.4, human_override_rate: .1, queue_depth: invoices.filter((x) => ['flagged', 'review'].includes(x.status)).length, jobs_in_flight: 1, cleared_without_human_pct: 72, throughput_per_minute: 3.2, weekly: [4, 6, 5, 9, 7, 8, 12].map((c, i) => ({ day: '2026-11-' + (16 + i), count: c })), manual_baseline_minutes_per_invoice: 4, minutes_saved: 36 });
    if (p === '/invoices' && req.method === 'GET') { let l = invoices.slice(); const q = (u.searchParams.get('q') || '').toLowerCase(), s = u.searchParams.get('status'); if (q) l = l.filter((x) => (x.vendor + x.number).toLowerCase().includes(q)); if (s) l = l.filter((x) => x.status === s); return send(res, 200, { total: l.length, page: 1, page_size: +u.searchParams.get('page_size') || 25, items: l }); }
    if (p === '/invoices/upload') return send(res, 200, { results: [{ filename: 'a.png', status: 'queued', invoice_id: 6 }, { filename: 'b.png', status: 'exact_repeat', invoice_id: 1 }, { filename: 'c.exe', status: 'rejected', reason: 'Unsupported file type. Use PDF, PNG or JPEG' }], queued: 1, exact_repeats: 1, rejected: 1 });
    let m;
    if ((m = /^\/invoices\/(\d+)\/file$/.exec(p))) { res.writeHead(200, { 'Content-Type': 'image/png' }); return res.end(png); }
    if ((m = /^\/invoices\/(\d+)\/fields$/.exec(p))) { const i = invoices.find((x) => x.id == m[1]); if (!need('reviewer')) return; if (j.total) i.amount = j.total; i.status = 'approved'; i.human_override = true; return send(res, 200, detail(i)); }
    if ((m = /^\/invoices\/(\d+)$/.exec(p))) { const i = invoices.find((x) => x.id == m[1]); return i ? send(res, 200, detail(i)) : send(res, 404, { detail: 'Invoice not found' }); }
    if (p === '/review') { if (!need('reviewer')) return; const items = invoices.filter((x) => ['flagged', 'review'].includes(x.status)).map((x) => Object.assign({}, x, { original: x.dup_of ? invoices.find((y) => y.id === x.dup_of) : null, diff: x.dup_of ? [{ field: 'vendor_name', this: x.vendor, earlier: x.vendor, different: false }, { field: 'invoice_number', this: x.number, earlier: 'INV-1001', different: true }, { field: 'total', this: x.amount, earlier: 48200, different: false }] : [], checks_failed: x.status === 'review' ? [{ name: 'tax', ok: false, message: 'Subtotal 7000.00 + tax 1080.00 = 8080.00, but total is 8400.00' }] : [] })); return send(res, 200, { total: items.length, items }); }
    if ((m = /^\/review\/(\d+)\/(approve|reject-repeat|mark-different)$/.exec(p))) { if (!need('reviewer')) return; const i = invoices.find((x) => x.id == m[1]); i.status = m[2] === 'reject-repeat' ? 'rejected' : 'approved'; return send(res, 200, detail(i)); }
    if (p === '/health/pipeline') { if (!need('reviewer')) return; return send(res, 200, { overall: incidents.some((i) => i.status === 'open') ? 'red' : 'green', cards: [{ key: 'a', label: 'Extraction success', value: '61%', status: 'red' }, { key: 'b', label: 'Jobs waiting', value: 48, status: 'amber' }, { key: 'c', label: 'Workers running', value: 4, status: 'green' }], metrics: {}, incidents, time_to_diagnosis: { average_seconds: 42, manual_baseline_seconds: 1200 } }); }
    if ((m = /^\/incidents\/(\d+)\/recover$/.exec(p))) { incidents[0].status = 'recovered'; return send(res, 200, Object.assign({}, incidents[0], { actions: ['workers restarted'] })); }
    if (p === '/jobs/failed') { if (!need('reviewer')) return; return send(res, 200, { total: 1, items: [{ id: 7, invoice_id: 5, invoice: '', vendor: '', filename: 'x.png', status: 'dead', attempts: 4, max_attempts: 4, error: 'ExtractionError: Extractor is down', next_try: null }] }); }
    if (p === '/jobs/retry-all') return send(res, 200, { retried: 1 });
    if (/^\/jobs\/\d+\/retry$/.test(p)) return send(res, 200, {});
    if (p === '/vendors') { if (!need('reviewer')) return; return send(res, 200, { total: 2, items: [{ id: 1, name: 'Sharma Traders', gstin: '27AABCS1429B1ZB', invoices: 4, repeats: 1, trust_score: 82 }, { id: 2, name: 'Gupta Steel Works', gstin: '', invoices: 2, repeats: 0, trust_score: 92 }] }); }
    if ((m = /^\/vendors\/(\d+)$/.exec(p))) return send(res, 200, { id: 1, name: 'Sharma Traders', gstin: '27AABCS1429B1ZB', bank: '••4471', trust_score: 82, since: '2026-09-01', invoices: [{ id: 1, number: 'INV-1001', date: '2026-11-14', amount: 48200, status: 'approved', dup_level: '' }], bank_changes: [{ invoice_id: 3, from: '••4471', to: '••9028', at: new Date().toISOString() }] });
    if (p === '/audit/verify') return send(res, 200, { ok: true, checked: 120, first_bad_id: null });
    if (p === '/audit') { if (!need('reviewer')) return; return send(res, 200, { total: 2, items: [{ id: 2, ts: '2026-11-22T08:00:02.000Z', actor: 'pipeline', action: 'invoice.routed', target: 'invoice:3', detail: {}, trace_id: 'abc123' }, { id: 1, ts: '2026-11-22T08:00:00.000Z', actor: 'upload', action: 'invoice.received', target: 'invoice:3', detail: {}, trace_id: 'abc123' }] }); }
    if (p === '/ask') return send(res, 200, { answer: 'No vendor was paid twice this quarter. 3 repeats were caught before payment: Sharma Traders (3).', data: [] });
    if (p === '/settings' && req.method === 'GET') return send(res, 200, { settings, connections: { mailbox: false, twilio: false, slack: false, claude: false, clamav: false }, can_edit: session.role === 'admin' });
    if (p === '/settings/integrations' && req.method === 'GET') { if (!need('admin')) return; return send(res, 200, Object.fromEntries(['slack_webhook', 'smtp_host', 'smtp_port', 'smtp_user', 'smtp_password', 'smtp_from', 'public_url', 'imap_host', 'imap_user', 'imap_password', 'imap_folder', 'anthropic_api_key', 'twilio_auth_token', 'clamav_host'].map((k) => [k, integ[k] || { source: '', value: '' }]))); }
    if (p === '/settings/integrations' && req.method === 'PUT') { if (!need('admin')) return; for (const [k, v] of Object.entries(j)) integ[k] = v ? { source: 'app', value: k.match(/password|webhook|key|token/) ? '' : v } : { source: '', value: '' }; return send(res, 200, { ok: true }); }
    if (p === '/settings/integrations/test' && req.method === 'POST') return send(res, 200, { ok: true, detail: 'Test message posted to Slack' });
    if (p === '/settings' && req.method === 'PUT') { if (!need('admin')) return; Object.assign(settings, j); return send(res, 200, { settings, connections: {}, can_edit: true }); }
    if (p === '/users') { if (!need('admin')) return; return send(res, 200, users); }
    if (/^\/users\/\d+\/(role|active)$/.test(p)) return send(res, 200, users[0]);
    if (p.startsWith('/demo/')) { if (!need('admin')) return; return send(res, 200, { scenario: p.slice(6), note: 'Extractor switched off.' }); }
    if (p === '/auth/change-password') return send(res, 200, { ok: true });
    send(res, 404, { detail: 'nf ' + p });
  });
}).listen(8765, () => console.log('mock on 8765'));

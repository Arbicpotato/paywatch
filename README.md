# PayWatch backend

FastAPI + PostgreSQL. **An AI accounts team that never pays twice, and an on-call engineer that tells you the
moment money stops flowing correctly.** Every invoice, from any channel, goes through one pipeline:

```
receive -> fingerprint (SHA-256) -> extract -> validate -> duplicate + fraud check -> route -> audit log
```

Clean invoices are approved on their own; flagged or low-confidence ones wait in a review queue with the exact
reason. A second layer watches the pipeline itself, opens an incident when something breaks, explains the likely
cause with evidence, and alerts the right person. Rule-based code makes every final decision; AI (optional) only
reads fields.

**The web app is included** and served by the backend itself at `http://localhost:8000/app/` (plain HTML, CSS and
JavaScript in `frontend/`, no build step): dashboard with live tiles, invoice list and detail with the original file
beside the extracted fields, review queue with side-by-side comparison, health and incidents, upload, vendors, failed
jobs, audit log with Ask PayWatch, settings, light and dark mode, a Ctrl+K command palette, and sign-in with email or Google.

Built so far, by feature-list section: intake (upload, ZIP, watched folder, email toggle, WhatsApp, simulator),
queue with retries and dead-letter, extraction behind one swappable function, rule-based validation, three-level
duplicate detection, fraud flags, review queue, dashboard stats, health and incidents, failed jobs, vendors, chaos
panel, Ask PayWatch, settings, accounts and roles, tamper-evident audit trail. The step-by-step history is in
`docs/BUILD_LOG.md` (continues Section 17 of the feature list from Entry 016).

## Run it (one command, no paid keys)

```bash
docker compose up --build
```

Open **http://localhost:8000/**. The first time, you see a **Welcome** screen: enter your name, email and a password. That creates your admin account, and nobody else can use that screen afterwards.

Then invite your team from **Settings → Users and roles → Invite someone**. Pick an email and a role; they get a one-time link that creates their account with that role. People can also sign in with Google or Firebase once you set those in `.env`.

Just want to look around with ready-made accounts? Set `PAYWATCH_SEED_DEMO=true` in `.env` before the first start. That creates `admin@`, `reviewer@` and `uploader@paywatch.demo`, with a random password printed once in the `api` log (`PAYWATCH_SEED_PASSWORD` overrides it).

**Deploying for real?** Set `PAYWATCH_ENV=prod` (and `PAYWATCH_SECRET_KEY`). The default `dev` mode turns on the demo buttons, the chaos panel and `/docs`.

Try it:

```bash
curl -i -c jar -H 'Content-Type: application/json' \
  -d '{"email":"<your admin email>","password":"<your password>"}' localhost:8000/auth/login
curl -b jar localhost:8000/auth/me
curl -b jar localhost:8000/audit/verify
```

Drop some invoices in and watch them move (admin cookie from the login above):

```bash
docker compose exec api python -m app.simulate --count 200     # 200 synthetic invoices: clean, blurry, repeats, typos
curl -b jar localhost:8000/stats/dashboard
curl -b jar localhost:8000/review                               # only what needs a person
curl -b jar -X POST localhost:8000/demo/break-extractor         # chaos: extractor goes down
curl -b jar localhost:8000/health/pipeline                      # incident with cause, evidence, owner
```

Benchmark (no database needed): `python -m app.benchmark --count 100` prints field accuracy and duplicate
precision and recall against ground truth.

## Firebase sign-in: phone OTP and email link (optional)
Create a Firebase project, enable Phone and Email/Password (with Email link) under Authentication, register a Web app, and put its `projectId`, `apiKey`, `authDomain` and `appId` in `.env` as `FIREBASE_PROJECT_ID`, `FIREBASE_API_KEY`, `FIREBASE_AUTH_DOMAIN`, `FIREBASE_APP_ID`. These are public values. The backend only checks the token Firebase issues; roles stay in our database. Real SMS may need Firebase's paid plan; use test phone numbers for a demo.

## Google sign-in (optional)

Off by default; the local email and password accounts always work, so anyone can run the repo with nothing to configure.
To turn it on:

1. Go to https://console.cloud.google.com/apis/credentials, create a project if needed, and choose **Create credentials > OAuth client ID > Web application**.
2. Under **Authorized JavaScript origins** add `http://localhost:8000` (and your public URL if you deploy). No redirect URI is needed.
3. Copy the client ID (it ends in `.apps.googleusercontent.com`) into `.env` as `GOOGLE_CLIENT_ID=...` and restart (`docker compose up`).
4. On the OAuth consent screen, set the publishing status to **In production** if people outside your test-user list need to sign in (the basic scopes used here need no Google review).

How it works: the browser gets a signed ID token from Google; `POST /auth/google` checks the signature against Google's
public keys, the audience (your client ID), issuer, expiry and that the email is verified, then signs the person in with the
normal session cookie. A first-time Google user becomes an **uploader**; roles are never taken from Google, and an existing
account with the same verified email is signed in with its stored role. `PAYWATCH_GOOGLE_ALLOWED_DOMAIN=yourcompany.com`
limits sign-in to one Google Workspace domain. The client ID is public by design; there is no client secret in this flow.

## Configuration (environment variables, see `.env.example`)

| Variable | Default | Meaning |
|---|---|---|
| `PAYWATCH_EXTRACTOR` | `local` | `local` (free: PDF text or Tesseract OCR, then rules), `claude` (needs `ANTHROPIC_API_KEY`), `auto` (local first, Claude only when unsure). Admins can also switch it in Settings. |
| `PAYWATCH_WATCH_DIR` | empty | Folder polled every 2 s; files are ingested then moved to `processed/`. |
| `PAYWATCH_MAIL_DIR` or `PAYWATCH_IMAP_*` | empty | Email intake source: a folder of `.eml` files (local test mailbox) or IMAP with an app password. The on/off toggle is in Settings. |
| `TWILIO_AUTH_TOKEN` | empty | Turns on signature checking for `/intake/whatsapp`. Use the public HTTPS URL in the Twilio console; behind a proxy make sure the proxy passes the original scheme and host. |
| `PAYWATCH_SLACK_WEBHOOK` | empty | Incident alerts go here, routed by failure type to the owner set in Settings. |
| `PAYWATCH_CLAMAV_HOST` | empty | `host:port` of ClamAV; uploads are scanned, and rejected if the scanner is unreachable. |
| `PAYWATCH_MAX_UPLOAD_MB`, `PAYWATCH_EXTRACT_CONCURRENCY`, `PAYWATCH_MAX_ATTEMPTS`, `PAYWATCH_BACKOFF_BASE_SECONDS` | 10, 4, 4, 2 | File cap, parallel extractions, tries before dead-letter, first retry delay (doubles each time). |
| `GOOGLE_CLIENT_ID`, `PAYWATCH_GOOGLE_ALLOWED_DOMAIN` | empty | Google sign-in (see above). |
| `PAYWATCH_DEMO_ENABLED` | true (false in prod) | The `/demo/*` chaos panel. |

Slack, SMTP, IMAP, the Claude key, Twilio and ClamAV can also be set by an admin in **Settings → Integrations**; a value saved there overrides the `.env` line and secrets are stored encrypted. The API never returns a secret. Firebase and Google sign-in stay in `.env`.

## How the important parts work

- **Idempotency**: the file hash is unique in the database, and there is one job per invoice. Uploading the same bytes twice, re-running a job, or retrying from the dead-letter view never creates a second record. Review decisions are idempotent too (a double click does nothing; flipping a finished decision returns 409).
- **Queue**: a jobs table (Postgres `FOR UPDATE SKIP LOCKED`), N worker threads, exponential backoff with jitter, dead-letter after the max tries (the invoice then drops to the human review queue so nothing is lost), one-click retry, and jobs held by a killed worker are reclaimed after 90 s.
- **Extraction**: `extract_invoice(data, filename, content_type)`. Per-field confidence; low-confidence fields are highlighted for review. Text inside an invoice is untrusted: the parser only pulls labelled fields, model output is coerced to a fixed schema, and nothing in an invoice can trigger an action.
- **Duplicates**: level 1 exact (same file hash, or same vendor plus normalised invoice number); level 2 re-sent (hash of normalised fields, so a PDF, a phone photo and a forward match); level 3 sneaky (look-alike characters such as INV-1042 vs INV-1O42, fuzzy number match, amount within 2%, dates within 5 days). Every match returns the earlier invoice, a score and the reasons for the "Why was this flagged?" panel.
- **Fraud flags**: bank detail change (blocks until a person confirms), amount far above the vendor's usual, out-of-sequence or differently shaped invoice number, round amounts, weekend or odd-hour submission, same number from another vendor, new vendor. Vendor trust score comes from repeats, bank changes and rejections.
- **On-call layer**: failure rate, queue depth, latency, repeat rate and worker health are computed from the audit trail. Incidents open when the failure rate jumps well above the previous hour, repeat flags spike, or the queue stalls. Each incident has ranked hypotheses with confidence ("I'm not sure" below 60%), supporting log lines, recent changes, an owner and a time-to-diagnosis figure against a 20-minute manual baseline.
- **Audit and trace IDs**: every step writes a hash-chained audit event with the request's trace ID, so one invoice can be followed end to end (`GET /invoices/{id}` returns its timeline). The database refuses edits or deletes of audit rows.

## Tests


```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

Tests use in-memory SQLite, so they need no Postgres. Without FastAPI installed you can still run the logic tests:
`python -m unittest tests.test_core tests.test_logic tests.test_google_logic` (hashing, tokens, roles, audit chain, validation, duplicates, fraud flags, OCR round trip, Google token checks).
The web app has its own browser test in `frontend-tests/` (29 checks, against a mock of the API).
`tests/test_pipeline_api.py` covers the whole pipeline through the HTTP API.

## What is in here

- **Passwords**: scrypt (standard library), per-user salt, parameters stored in each hash so the cost can be raised later. 8 to 128 characters.
- **Login**: one generic error for every failure and equal timing for unknown emails, so the API never reveals who has an account. Failed logins are counted per email and IP address: 5 wrong passwords lock that pair for 10 minutes. Logout and password change end every older session.
- **Sessions**: signed token in an HTTP-only, SameSite=Lax cookie (Secure in prod). Role and active flag are read from the database on every request, so a role change or a disabled account takes effect immediately.
- **Roles**: uploader < reviewer < admin, enforced per endpoint by `require_role`. Sign-up always creates an uploader. The last admin cannot be demoted or disabled (rows are locked so two admins cannot do it to each other at once).
- **Audit trail**: every login, failure, sign-up, role change and password change is recorded in the same database transaction as the action. Each record contains the hash of the previous one, so changing or removing an old record is detectable (`GET /audit/verify`). The ORM refuses updates and deletes, and on Postgres a trigger does too. Passwords are never logged.
- **Trace IDs**: every request gets one (or accepts a clean `X-Trace-Id`), returns it, and writes it into the audit trail.
- **Secrets**: environment variables only. In `prod` the app refuses to start without `PAYWATCH_SECRET_KEY`; in dev it generates a random one.

## Honest limits

- **What was and was not run where this was built**: FastAPI, SQLAlchemy and psycopg could not be installed there (no network). The pure-Python logic (validation, duplicates, fraud flags, extraction with real Tesseract OCR, hashing, audit chain) was executed: 51 tests pass. The web layer, the database code (queue, pipeline, routers, watchers) and `tests/test_pipeline_api.py` were written and statically checked (every import and name resolves) but **not executed**. Run `pytest` and `docker compose up` first and report anything that fails; expect a few small fixes.
- **Benchmark numbers are on synthetic invoices** rendered in one clean font (100 invoices: GSTIN 99%, total 100%, duplicates precision and recall 100%). Real phone photos will score lower. The free-versus-paid model comparison needs a run with an API key.
- The paid Claude provider is implemented but untested (no key or network where it was built).
- Tables are created with `create_all`. A real deployment should use Alembic migrations.
- Email: IMAP and the local `.eml` folder are implemented but were not tested against a real mailbox. WhatsApp replies say "Received WA-<id>, status: under review"; the vendor's own invoice number is not known until the invoice is read.
- Approval routing by department and reminders and escalation, purchase-order matching, multi-language invoices, the weekly summary email, and Google sign-in (P1/P2 or nice-to-have items) are not built.
- Google sign-in needs the browser to reach accounts.google.com; if it cannot, the page says so and the email login still works.
- A signed token cannot be revoked one by one before it expires (disabling the account stops it at once). No per-IP rate limit yet; put a reverse proxy in front.
- Production plan items (encryption at rest, multi-tenant isolation, retention, second-approver callbacks, secrets vault, compliance roadmap) are described in the feature list, not built.

## Libraries used (hackathon rule: list them)

FastAPI, Uvicorn, SQLAlchemy, psycopg, PyJWT (with `cryptography` for Google's RS256 tokens), python-multipart, pypdf, Pillow, pytesseract, RapidFuzz (runtime); Tesseract OCR (installed in the Docker image); pytest, httpx (tests); PostgreSQL 16 (Docker image). Optional services (public APIs, all off by default): Google Identity Services and Google's public signing keys (sign-in), ClamAV (malware scan), Twilio (WhatsApp), Slack webhook (alerts), Claude API (paid reading model). The web app uses no framework or CDN library; fonts are the system fonts. No models are downloaded; the default setup needs no paid keys.

## Upgrading an existing database

`create_all` creates new tables but never changes existing ones. If you already have data, run this once (Postgres):

```sql
ALTER TABLE users ADD COLUMN IF NOT EXISTS tokens_valid_after TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS ix_audit_action_ts ON audit_events (action, ts);
-- optional: DROP TABLE corrections;  (no longer used)
```

## Inviting people

Admins invite people from **Settings → Users and roles → Invite someone**: pick an email and a role. The person gets a one-time link (valid 7 days) that creates their account with that role. Set `PAYWATCH_SMTP_*` and `PAYWATCH_PUBLIC_URL` in `.env` to have it emailed; without SMTP the link is shown for you to copy.

To make the first admin without signing in: `docker compose exec api python -m app.invite you@company.com admin`.
Sign-up is invite-only by default (`PAYWATCH_ALLOW_SIGNUP=false`). Set it to `true` only if you want anyone to be able to register as an uploader.

# PayWatch build log (backend)

Continues Section 17 of the Feature List (entries 001 to 015 live there). Newest entry at the bottom.
Format: one entry per stage, with what was built, how it was checked, and what is still open.

**Entry 016 · 21 Nov 2026 · Action: backend audit before completing it**
Read the delivered backend zip against the feature list and the API plan (`docs/API.md`).
- Built and tested earlier: auth, roles, sessions, users, hash-chained audit trail, trace IDs.
- Not built (all marked "Next"): upload and fingerprinting, job queue with retries and dead-letter, extraction provider interface, validation, three-level duplicate detection, fraud flags, review queue, dashboard stats, health and incidents, failed jobs, vendors, chaos demo endpoints, ask, settings, WhatsApp intake, email and folder watchers, simulator.
- Environment limit: FastAPI, SQLAlchemy and rapidfuzz are not installed where this is being built and cannot be installed (no network). Pure-Python logic will be unit tested; the web layer will be statically checked only.
- Plan: build in the order of Section 14 of the feature list, one log entry per stage.

**Entry 017 · 21 Nov 2026 · Action: pipeline tables and settings (build step 1)**
Added tables `vendors`, `bank_changes`, `invoices`, `jobs`, `incidents`, `app_settings`, `corrections` in `app/models.py`, and the new environment settings in `app/config.py` (storage folder, 10 MB cap, extractor choice, worker and retry knobs, demo switch).
- Idempotency is in the database: `invoices.file_sha256` is unique, `jobs` is unique per (kind, invoice), so reprocessing the same file or job can never create a second record.
- Status: compiles. Not run against a database (SQLAlchemy not installed here).

**Entry 018 · 21 Nov 2026 · Action: validation, duplicate detection and fraud flags (build steps 3 and 4, logic only)**
- `app/validation.py`: GSTIN format and checksum, CGST = SGST, line items = subtotal, subtotal + tax = total, required fields, date sanity, currency, invoice-number shape against vendor history. Every failure returns the exact reason.
- `app/dedupe.py`: level 1 exact (same file hash, or same vendor plus normalised number), level 2 re-sent (hash of normalised fields), level 3 sneaky (look-alike characters, RapidFuzz or difflib similarity, amount within 2%, dates within 5 days) with a score and reasons.
- `app/anomaly.py`: bank detail change, amount far above the vendor's usual, out-of-sequence number, number format change, round amounts, weekend or odd-hour, same number from another vendor, new vendor; plus the trust score.
- Status: unit tested (`tests/test_logic.py`).

**Entry 019 · 21 Nov 2026 · Action: extraction behind one interface, plus the synthetic generator (build step 3)**
- `app/extraction.py`: `extract_invoice(data, filename, content_type)` with providers `local` (PDF text layer or Tesseract, then a rule parser), `claude` (needs a key, output coerced to a fixed schema) and `auto` (local first, Claude only on low confidence or totals that do not add up). Per-field confidence. A chaos switch breaks the extractor on demand. Text inside invoices is never followed as instructions.
- `app/synth.py`: synthetic invoices with ground truth, rendered as PNG or PDF, optional blur, and the INV-1042 to INV-1O42 typo maker.
- Status: 17 logic tests pass here, including a real OCR round trip on a PNG and a PDF. The Claude provider was not called (no key, no network).

**Entry 020 · 21 Nov 2026 · Action: intake, job queue and shared pipeline (build steps 1, 2 and 3, database side)**
- `app/intake.py`: one `ingest_one` for every channel. File type is read from the first bytes (not the name), 10 MB cap, ZIP expansion with zip-bomb limits, optional ClamAV scan (fails closed), SHA-256 fingerprint, atomic file write. Same bytes twice returns `exact_repeat` and creates nothing.
- `app/jobqueue.py`: database-backed queue. Idempotent enqueue, `FOR UPDATE SKIP LOCKED` claim, exponential backoff with jitter, dead-letter state after the max tries (the invoice then drops to the human review queue), one-click retry, stale-lock reclaim so a killed worker's job is not lost, N worker threads as the concurrency cap.
- `app/pipeline.py`: extract, validate, duplicate check (only earlier invoices count as the original), fraud flags, route (approved, review, flagged), and an audit event for every step. Human edits re-run the same `evaluate` step.
- Status: compiles. Not run (SQLAlchemy not installed here). Needs a first `pytest` on your machine.

**Entry 021 · 21 Nov 2026 · Action: on-call layer (build step 8)**
Metrics, anomaly detection, incidents, alert routing. See `app/observability.py`.
- Detection rules: extraction failure rate over 25% and 20 points above the previous hour; duplicate flags at 5 or more and at least 3x normal; queue stuck when 3 or more jobs wait over 30 seconds with no worker alive. Each incident carries ranked hypotheses with confidence (below 60% it says "I'm not sure" and lists the guesses), the evidence lines, the owner it was routed to, and a time-to-diagnosis figure against a 20-minute manual baseline.
- Alerts go to the owner set in Settings by failure type, via a Slack webhook when configured; otherwise they are logged and shown in the app.
- After a recovery, the health metrics start counting from that moment, so an incident does not reopen on old events.

**Entry 022 · 21 Nov 2026 · Action: API endpoints, watchers, simulator, chaos panel (build steps 2, 5, 6, 7, 9, 10)**
All endpoints in `docs/API.md` marked "Next" now exist:
- `routers/invoices.py` upload (multi-file and ZIP), list with search, filter and sort, detail (fields with confidence, checks, flags, why, original, timeline), original file, inline field edit (stored as corrections, counted as a human override, re-validated).
- `routers/review.py` review queue with the suspected original and a field diff, approve, reject-repeat, mark-different. Double clicks are harmless; conflicting decisions return 409.
- `routers/stats.py` dashboard numbers. `routers/ops.py` health, incidents and recover, failed jobs and retry, vendors, Ask PayWatch (fixed queries only). `routers/settings.py` read for all, save for admins only. `routers/demo.py` chaos panel. `routers/whatsapp.py` Twilio webhook with signature check.
- `watchers.py` folder watcher, email inbox worker with the on/off toggle (IMAP or a local folder of .eml files), incident detector. `simulate.py` drops 200 to 500 synthetic invoices and writes `truth.json`.
- Fixes made while reviewing my own code: audit-chain lock is now taken first by anything that writes several rows (stops two workers deadlocking on Postgres), blocking calls inside async routes now run in a thread pool.
- Status: all files compile and an import and name check passes. Not executed (FastAPI and SQLAlchemy not installed here).

**Entry 023 · 21 Nov 2026 · Action: benchmark and tests (build step 11)**
- `app/benchmark.py` (`python -m app.benchmark --count 100`): runs synthetic invoices with known ground truth through the real extractor (Tesseract plus rules, no paid model) and the duplicate detector, no database needed.
- First run, 100 invoices (clean, blurry, exact, re-sent and typo repeats, tax errors): vendor 100%, date 100%, total 100%, GSTIN 99%, invoice number 78% exact and 100% when O and 0 are treated as the same character. Duplicate detection: precision 100%, recall 100% on all three levels (9 repeats, 0 false alarms). Speed on this machine: about 210 invoices per minute with 4 threads, against a manual baseline of roughly 4 minutes per invoice (an assumption, not a measurement).
- Changes made from what the benchmark showed: GSTIN look-alike repair (one character, only accepted if the checksum then passes, confidence lowered so a person sees it).
- Caveat: this is synthetic data rendered in one clean font, so real photos will score lower. The free-versus-paid comparison table still needs a run with an API key (`PAYWATCH_EXTRACTOR=claude`).
- `tests/test_logic.py`: 18 tests, all pass here. `tests/test_pipeline_api.py`: 13 end-to-end tests of upload, idempotency, re-sent and typo repeats, review actions, inline edit, ZIP and file-type rejection, retries to dead-letter and one-click retry, chaos incident and recovery, settings, roles, audit chain still verifying. These could NOT be executed here and need a first run.

**Entry 024 · 21 Nov 2026 · Action: docs updated and backend packaged**
README rewritten (what it is, one-command run, configuration table, how the pipeline works, honest limits, libraries), `docs/API.md` marked built with the rules for statuses and overrides, Dockerfile now installs Tesseract, compose adds a volume for stored files, `.env.example` lists every new setting.
- Status: 42 logic and core tests pass here. Web layer, database code and the 13 API tests are written and statically checked but NOT executed.
- Next step for the team: `pip install -r requirements-dev.txt && pytest`, then `docker compose up --build`, then `python -m app.simulate --count 200`. Report failures; expect a few small fixes in code that has never run.
- Still open from the feature list: approval routing with reminders and escalation, PO three-way matching, multi-language invoices, weekly summary email, Google sign-in, real-mailbox and real-Twilio testing, the free-versus-paid comparison run.

**Entry 025 · 22 Nov 2026 · Action: first real start of the backend (Docker on Windows)**
Ran `docker compose up --build` on the team's machine. Image built (Tesseract and Python dependencies installed), Postgres 16 became healthy, the seed created the 3 demo accounts, and Uvicorn reported "Application startup complete" with no errors.
- What this proves: every module imports, tables and the append-only audit trigger were created on real Postgres, the workers and watchers start without crashing.
- Not yet proven: the endpoints themselves (login through the API, upload, queue processing, review, incidents). The 13 API tests and a manual run through `/docs` are the next check.
- Note: `PAYWATCH_SECRET_KEY` is unset, so a random key is used and sessions end on every restart. Fine for the demo; set it in `.env` for anything longer-lived.

**Entry 026 · 22 Nov 2026 · Action: first end-to-end run, one bug found and fixed**
Ran `python -m app.simulate --count 50` inside the container. 49 invoices were queued and 1 was stopped as an exact repeat at upload, so intake, fingerprinting and idempotency work on real Postgres. The command then crashed with a permission error writing `truth.json` into the app folder, which the container user cannot write to.
- Fix: the file is now written next to the storage folder (`/srv/data/truth.json`), and a failure to write it no longer stops the run. In folder mode the file goes inside the output folder, so the watcher moves it with the rest.
- The API listing at `/docs` showed all 35 routes and 12 schemas, so the whole application loads on real FastAPI.
- Still to confirm: that the workers process the 49 queued invoices (dashboard and invoice list).

**Entry 027 · 22 Nov 2026 · Action: Google sign-in added to the backend**
- `app/google_auth.py` checks the ID token Google gives the browser: RS256 signature against Google's public keys (cached), audience equals our client ID, issuer, expiry, email verified, optional Workspace domain. `GET /auth/config` tells the sign-in page whether to show the Google button; `POST /auth/google` signs the person in with the normal session cookie.
- Rules: a first-time Google user becomes an uploader (roles never come from Google); an existing account with the same verified email keeps its stored role; disabled accounts are refused; every success and failure is written to the audit trail; one generic 401 for any failure. No client secret is involved, and with `GOOGLE_CLIENT_ID` unset the feature is simply off.
- Hackathon rules (Entry 004): public APIs and open-source libraries are allowed if listed in the README. Google Identity Services and `cryptography` are listed there. No paid key is needed to run the repo. Please check the official rules page once, since it was not available when this was written.
- Status: 9 token tests pass here (forged signature, wrong audience, expired, wrong issuer, unverified email, unsigned and HS256-confusion tokens, domain limit). The 4 route tests in `tests/test_auth.py` are written but not run. Not tried with a real Google account.

**Entry 028 · 22 Nov 2026 · Action: the web app, served by the backend**
Replaced the clickable prototype's fake data with a real app in `frontend/` (plain HTML, CSS and JavaScript, no build step), reusing its colours, logos and animations. The backend serves it at `/app/` and redirects `/` there, so `docker compose up` gives one URL with everything.
- Pages: sign-in and sign-up (password or Google, demo-account buttons in dev), live dashboard tiles with counting numbers, invoices (search, filter, sort, paging), invoice detail (original file beside fields with confidence bars, validation checklist, "Why was this flagged?", suspected original, audit timeline, inline edit for reviewers), review queue with side-by-side comparison and one-click actions, health with incidents, ranked causes, evidence, recover button and the demo chaos panel, upload (drag and drop, ZIP, per-file results), vendors, failed jobs, audit log with chain verification and Ask PayWatch, settings (account, password, appearance, intake, thresholds, alert routing, reading model, connections, users and roles).
- Also kept from the prototype: splash screen, smooth page change, cursor lighting, day and night mode (always opens light), Ctrl+K palette. Pages that show live data refresh every 2.5 seconds unless the person is typing.
- Safety: every value from the server is escaped before display; the app never builds HTML from unescaped data.
- Not done: the animations from the Instagram reel, because the video could not be viewed. Send frames or a description.

**Entry 029 · 22 Nov 2026 · Action: browser test of the web app**
`frontend-tests/` holds a mock of the API (same response shapes) and a Playwright script. 29 checks pass in Chromium: sign-in errors, all nine pages render, search, detail, inline edit, reject, incident recover, upload results, Ask PayWatch, chain verify, settings save, night mode, command palette, role gating (uploader sees 4 pages and is blocked from Review), and no horizontal scroll at phone width.
- Found and fixed on the way: the splash screen showed a white logo on a cream background.
- Limit: this proves the screens against a mock, not against the real backend. First contact with the real API may show small mismatches.

**Entry 030 · 22 Nov 2026 · Action: landing page and 60-30-10 colours**
Added `frontend/landing.html`, a single-file cinematic landing hero (headline, live event chip, three stats; background video from a public shelf, with a drawn fallback if it cannot load). Applied the 60-30-10 rule in `styles.css`: cream and white as base, navy as secondary (sidebar, stat tiles, table heads), blue as accent (money tile, active nav and filter, primary buttons).
- Measured from screenshots: dashboard went from about 73/23/2 to 53/38/6 (base/navy/accent). List pages stay near 80/17/1 because they are mostly white tables.
- Limit: the video could not be loaded where it was built, so the landing page was checked for layout only.

**Entry 031 · 22 Nov 2026 · Action: Firebase sign-in (phone OTP and email link)**
New `app/firebase_auth.py` checks the Firebase ID token (signature against Google's public keys, project, issuer, expiry) with no Admin SDK and no secret key. New `POST /auth/firebase` signs in or creates an uploader, never takes roles from Firebase, and writes `auth.firebase_login`, `auth.firebase_signup` and `auth.firebase_failed` to the audit trail. `/auth/config` returns the public web config. The sign-in page gains Phone OTP and Email link views.
- Email must be verified by Firebase. Phone-only users get a placeholder address built from the number.
- Settings: `FIREBASE_PROJECT_ID`, `FIREBASE_API_KEY`, `FIREBASE_AUTH_DOMAIN`, `FIREBASE_APP_ID` (all public values). Unset means the buttons are hidden.
- Tests: 3 token checks pass. The route and the browser flow have not been run against a real Firebase project.
- Limit: Firebase has no emailed code, only a sign-in link. Real SMS may need the paid Blaze plan; test phone numbers are the free route for a demo.
- Known gap: the old password sign-up form does not verify email ownership.


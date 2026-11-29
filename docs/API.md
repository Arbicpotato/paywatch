# PayWatch API: endpoint list

Roles are ranked **uploader < reviewer < admin**; each endpoint says the lowest role allowed.
All endpoints return JSON. Sessions use an HTTP-only cookie (`pw_session`); an
`Authorization: Bearer <token>` header also works for scripts. Every response carries `X-Trace-Id`.
Errors look like `{"detail": "message"}`.

Status: **Built** = in this repo. Everything below is built; see `docs/BUILD_LOG.md` for what was and was not executed.

## Auth and users (Built)

| Method | Path | Role | Purpose |
|---|---|---|---|
| POST | /auth/login | public | `{email, password}` → user, sets cookie. One generic 401 for every failure. Locks the account after 5 failures for 10 min. |
| POST | /auth/signup | public | `{name, email, password}` → new **uploader**, signed in. Role cannot be chosen. Can be switched off with `PAYWATCH_ALLOW_SIGNUP=false`. |
| GET | /auth/config | public | `{google_client_id, allow_signup, demo_accounts}`: what the sign-in page should show. |
| POST | /auth/google | public | `{credential}` (Google ID token) → user, sets cookie. First-time users become uploaders; roles never come from Google. One generic 401 on any failure. |
| POST | /auth/logout | any | Clears the cookie. |
| GET | /auth/me | uploader | Current user. |
| POST | /auth/change-password | uploader | `{current_password, new_password}` |
| GET | /users | admin | All users. |
| PATCH | /users/{id}/role | admin | `{role}`. The last admin cannot be demoted. |
| PATCH | /users/{id}/active | admin | `{is_active}`. Disabled users lose access at once. The last admin cannot be disabled. |
| GET | /audit | reviewer | `?q=&limit=&offset=` search of the audit trail (newest first). |
| GET | /audit/verify | admin | Re-checks the whole hash chain → `{ok, checked, first_bad_id}`. |
| GET | /health | public | Liveness and database check. |

## Invoices and intake (Built)

| Method | Path | Role | Purpose |
|---|---|---|---|
| POST | /invoices/upload | uploader | Multipart field `files`, many files or a ZIP. Each file: store, fingerprint (SHA-256), queue a job. Returns `{results:[{filename,status,invoice_id}],queued,exact_repeats,rejected}` where status is `queued`, `exact_repeat` (id of the match) or `rejected` (with reason). File type is read from the bytes; over 10 MB is rejected. |
| GET | /invoices | uploader | `?q=&status=&vendor=&sort=field:asc|desc&page=&page_size=`. Sort fields: date, amount, vendor, number, status, received, id. Returns `{total,page,page_size,items}`. |
| GET | /invoices/{id} | uploader | Detail: fields with confidence, validation checks, "Why flagged?" reasons, audit timeline. |
| GET | /invoices/{id}/file | uploader | The original file. |
| PATCH | /invoices/{id}/fields | reviewer | Inline edit of extracted fields (counts as a human override). |
| POST | /intake/whatsapp | public (signature-checked) | Twilio webhook (form). Saves the photo, queues a job, replies "Received WA-<id>, status: under review." Needs `TWILIO_AUTH_TOKEN`; refused in prod without it. |

## Review queue (Built)

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | /review | reviewer | Flagged and low-confidence invoices only, each with its suspected original. |
| POST | /review/{id}/approve | reviewer | |
| POST | /review/{id}/reject-repeat | reviewer | |
| POST | /review/{id}/mark-different | reviewer | Feeds the override-rate metric. |

## Dashboard, health and jobs (Built)

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | /stats/dashboard | uploader | Counts, money kept, share cleared without a human, queue depth, weekly series. |
| GET | /health/pipeline | reviewer | Health cards plus the incident feed with explanations. |
| POST | /incidents/{id}/recover | reviewer | |
| GET | /jobs/failed | reviewer | Dead-letter queue: what failed, why, tries so far. |
| POST | /jobs/{id}/retry | reviewer | One-click retry (idempotent). |
| POST | /jobs/retry-all | reviewer | |
| GET | /vendors, /vendors/{id} | reviewer | Trust score, history, bank-detail changes. |
| POST | /demo/{scenario} | admin | Chaos panel: `run-simulator` (`?count=`), `duplicate-burst`, `break-extractor`, `format-change`, `kill-worker`. Disabled when `PAYWATCH_ENV=prod`. Recover with `POST /incidents/{id}/recover`. |
| POST | /ask | reviewer | "Ask PayWatch": questions answered from the data. |

## Settings (Built)

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | /settings | uploader | Read-only for non-admins, as in the prototype. |
| PUT | /settings | admin | Intake toggle, mailbox interval, repeat threshold, approval limit, alert routing, reading-model choice. |

| GET | /settings/integrations | admin | Per field (Slack webhook, SMTP, public URL, IMAP, Claude key, Twilio token, ClamAV): `source` (`app`, `env` or empty) and, for non-secrets, the value. Secrets are never returned. |
| PUT | /settings/integrations | admin | Omit a field to leave it. A value overrides `.env` and applies at once; `""` removes it and falls back to `.env`. Secrets are encrypted with a key derived from `PAYWATCH_SECRET_KEY`. The audit trail records field names only. |
| POST | /settings/integrations/test | admin | `{"kind": "slack" \| "smtp"}`: sends one test message (SMTP: to the admin's own address). |

Changing `PAYWATCH_SECRET_KEY` makes saved secrets unreadable; PayWatch then falls back to `.env` for them. Re-enter them in Settings.
Firebase and Google sign-in values stay in `.env` only (the login page needs them before anyone signs in).

## Rules worth knowing

- Invoice statuses: `queued`, `processing`, `approved`, `flagged` (repeat or bank-detail change), `review` (failed check, low confidence, over the approval limit), `rejected`.
- Only `flagged` and `review` invoices can be decided; a repeated identical decision is a no-op, a conflicting one returns 409.
- `approve` of a flagged invoice and `mark-different` count as human overrides (dashboard `human_override_rate`); `reject-repeat` agrees with the system and does not.
- `PATCH /invoices/{id}/fields` accepts only these fields: vendor_name, gstin, invoice_number, invoice_date, due_date, po_number, bank_account, currency, subtotal, cgst, sgst, igst, total. Edited fields get confidence 1.0, each change is recorded in the audit trail, and the checks re-run. Approved or rejected invoices return 409 and cannot be edited.
- `/stats/dashboard` returns `money_kept_from_double_payment` (repeats held or rejected plus exact repeats stopped at upload), `cleared_without_human_pct`, `avg_processing_seconds`, `human_override_rate`, `queue_depth`, `throughput_per_minute`, a 7-day series and the minutes-saved estimate (assumes 4 minutes per invoice by hand).

- `POST /users/invites` (admin) `{email, role}` → `{link, expires_at, emailed}`. One-time registration link, valid 7 days.
- `POST /auth/invite-info` (public) `{token}` → `{email, role}`, or 400 if the link is invalid, used or expired.
- `POST /auth/signup` also accepts `invite` (the token): the account gets the invited role, the email must match, and signup works even when open sign-up is off.

# MailMind AI – API contract (v1.1)

This is the contract the web frontend builds against. The live, machine-readable schema is at
`GET /openapi.json` (interactive docs at `/docs`) whenever docs are enabled (always in development;
in production set `MAILMIND_EXPOSE_DOCS=true`).

- Base URL: `http://localhost:8000` locally (`uvicorn backend.main:app`), your Render/Docker URL in production.
- All paths below are under that base URL. JSON in, JSON out, UTF-8.
- Timestamps are ISO 8601 with offset (`2026-11-27T15:00:00+05:30`). Most objects also carry a
  ready-to-display `*_human` string (`"Fri, 27 Nov 2026 03:00 PM"`) and `relative` (`"today"`, `"in 7 days"`).
- Demo Mode runs on a fixed clock: "now" is Fri 27 Nov 2026 09:00 IST. Use `status.now` instead of the browser clock.

## 1. Authentication

Every endpoint except those marked **public** needs the header

```
X-Session-Token: <session_token>
```

Tokens are HMAC-signed, contain only the user id and expiry, and last `MAILMIND_SESSION_TTL_HOURS` (default 12 h).
On `401` the frontend should drop the token and show the login page. To log out call `POST /api/auth/logout`
(revokes every token of that user, i.e. "log out everywhere") and then forget the token.
Store the token in `sessionStorage` (or memory), not in a cookie and not in `localStorage` if you can avoid it.

### 1a. Login page bootstrap (public)

`GET /api/auth/config`

```json
{"app_name": "MailMind AI", "environment": "development", "demo_enabled": true,
 "google_configured": false, "google_login_url": "/api/auth/google/start", "calendar_write_enabled": false}
```

Show "Try the demo" only if `demo_enabled`, and "Sign in with Google" only if `google_configured`.

### 1b. Demo login (public)

`POST /api/auth/demo` → `{"session_token": "...", "user_id": 17, "mode": "demo"}`
Every call creates a **private throwaway demo account** for that visitor (about 1 s: it analyses 47 sample emails),
so visitors never see or affect each other. Demo accounts are deleted automatically after the session lifetime.
`403` if demo is disabled.

### 1c. Google sign-in (public, browser redirect)

1. Send the browser (full page navigation, not fetch) to `GET {API}/api/auth/google/start`. It sets a short-lived
   HttpOnly cookie that binds the sign-in to this browser (login-CSRF protection), so the callback must come back
   to the same browser.
2. Google shows consent, then redirects to the API callback `/api/auth/google/callback`.
3. The API redirects (303) the browser to **`{FRONTEND}/#/auth/callback?token=<session_token>&user_id=<id>`**
   or, on failure, **`{FRONTEND}/#/auth/callback?error=<url-encoded message>`**.
   `{FRONTEND}` is `MAILMIND_FRONTEND_URL` if set; otherwise, when the API serves the built web UI itself
   (see section 5), it is the API's own origin (`/#/auth/callback?...`).
4. The frontend's hash route `#/auth/callback` reads `token`/`error`, stores the token, clears the URL
   (`history.replaceState`), and navigates to the dashboard. Then call `POST /api/emails/sync` once to fetch mail.

Everything after `#` is the URL fragment, so the token is never sent to a server or leaked through `Referer`.
If neither a frontend URL nor a built UI is configured, the callback shows a plain HTML page (API-only use).

### 1d. Account

| Method | Path | Notes |
|---|---|---|
| GET | `/api/auth/status` | Who am I + system status (see below) |
| POST | `/api/auth/logout` | Revoke all of this user's session tokens → `{"logged_out": true}` |
| POST | `/api/auth/disconnect` | Revoke Google access and delete stored tokens → `{"disconnected": true}` |
| DELETE | `/api/auth/account?confirm=true` | Delete the account and all data. Add `&keep_account=true` to wipe data but stay signed in |

`GET /api/auth/status`

```json
{"user": {"id": 1, "email": "aarav.sharma@student.sitech.edu.in", "name": "Aarav Sharma (Demo)", "mode": "demo"},
 "mode": "demo", "gmail_connected": false, "gmail_scopes": [], "oauth_configured": false,
 "calendar_write_enabled": false, "calendar_available": false,
 "llm": "none", "llm_available": false, "embedder": "hashing-768", "vector_store": "chromadb",
 "sync": {"status": "ok", "last_sync": "Fri, 27 Nov 2026 09:00 AM", "error": "", "emails_fetched": 47},
 "timezone": "Asia/Kolkata", "now": "Fri, 27 Nov 2026 09:00 AM"}
```

`sync.status` is one of `never | running | ok | error`; show `sync.error` when it is `error`.

## 2. Shared object shapes

**EmailSummary** (lists)

```json
{"id": 47, "message_id": "demo-040", "subject": "Payment received - Examination fee",
 "sender": "Accounts Section <accounts@sitech.edu.in>", "received_at": "2026-11-27T08:30:00+05:30",
 "received_human": "Fri, 27 Nov 2026 08:30 AM", "category": "Administrative",
 "priority": "Critical | High | Medium | Low", "importance_score": 29, "summary": "...",
 "security": "Legitimate | Spam | Phishing | Promotional | Suspicious", "security_class": "...",
 "risk_level": "None | Low | Medium | High", "spam_probability": 0.05, "needs_reply": false, "is_read": false,
 "is_demo": true, "required_action": "", "importance_reasons": ["..."], "status": "processed"}
```

**EmailDetail** = EmailSummary plus
`body, recipient, attachments[{filename, mime_type, size}], links[{url, text}], classification_reason,
category_confidence, importance_factors{sender_relevance, content_relevance, urgency, action_required,
deadline_proximity, consequence, new_opportunity}, security_reasons[], security_recommendation,
security_confidence, user_category_override, user_security_override, processing_error, thread_id,
deadlines[Deadline], tasks[Task], changes[]`.

Email body text is untrusted: render it as plain text (never as HTML) and do not auto-link `links[].url`
when `security` is `Phishing` or `Suspicious`.

**Deadline**

```json
{"id": 34, "title": "Class Representatives Meeting", "description": "...",
 "deadline": "2026-11-27T15:00:00+05:30", "deadline_human": "Fri, 27 Nov 2026 03:00 PM", "relative": "today",
 "kind": "deadline | event", "type": "meeting", "priority": "Critical", "category": "Meetings and Events",
 "confidence": 0.85, "evidence": "...", "status": "Pending | Completed | Dismissed | Cancelled | Superseded",
 "action_required": true, "needs_verification": false, "verification_reason": "...",
 "change_type": "extended | postponed | cancelled | null", "supersedes_id": null,
 "source_email_id": 39, "source_subject": "...", "source_sender": "...", "source_received": "...",
 "calendar_status": null}
```

`deadline` can be `null` (undated / needs verification).

**Task**

```json
{"id": 48, "title": "Attend Class Representatives Meeting", "description": "...", "action_type": "Attendance",
 "mandatory": true, "deadline": "2026-11-27T15:00:00+05:30", "deadline_human": "...", "relative": "today",
 "priority": "Critical", "status": "Pending | Completed | Dismissed", "reason": "...", "confidence": 0.85,
 "evidence": "...", "completed_evidence": "", "source_email_id": 39, "source_subject": "...",
 "source_email_ids": [39], "deadline_id": 34, "overdue": false}
```

**RankedItem** ("what should I do next")

```json
{"task_id": 48, "email_id": 39, "title": "...", "why": "...", "deadline": "...", "deadline_human": "...",
 "bucket": "Do now | Complete today | This week | Can wait | Needs clarification", "score": 77.0,
 "urgency_label": "Very high", "factors": {"urgency": 100, "importance": 68, "deadline_proximity": 100,
 "consequence": 0, "action_requirement": 100}, "source_subject": "...", "source_sender": "...",
 "suggested_next_step": "...", "action_type": "Attendance", "mandatory": true,
 "needs_clarification_reason": "", "source_email_ids": [39]}
```

## 3. Endpoints

### Emails

| Method | Path | Query / body | Returns |
|---|---|---|---|
| POST | `/api/emails/sync` | – | `{"ok": true, "stored": 3, "skipped_existing": 44, ...}` or `{"ok": false, "error": "..."}` |
| GET | `/api/emails` | `search`, `category` (repeatable), `priority` (repeatable), `sender`, `date_from`, `date_to`, `limit` (1–1000, default 200), `offset` (≥0, default 0) | `EmailSummary[]`, newest first. Page by increasing `offset` until fewer than `limit` items come back |
| GET | `/api/emails/dashboard` | – | `{"now", "stats": {total_processed, important, critical, spam, suspicious, promotional, pending_tasks, overdue_tasks, upcoming_deadlines, unanswered, failed}, "critical_notices": EmailSummary[], "upcoming": Deadline[], ...}` |
| GET | `/api/emails/important` | – | `EmailSummary[]` |
| GET | `/api/emails/security` | – | `{"total_spam", "suspicious", "phishing", "low_risk", "promotional", "threats": EmailDetail[], ...}`. `suspicious` = phishing count (same as `dashboard.stats.suspicious`); `low_risk` = legitimate emails with some risk indicators |
| GET | `/api/emails/unanswered` | – | `EmailSummary[]` that need a reply |
| GET | `/api/emails/senders` | – | `string[]` (for a sender filter) |
| GET | `/api/emails/briefing` | `kind` = `morning | evening | weekly` | `{kind, generated_at, period, inbox_summary{...}, top_priorities: RankedItem[], upcoming_deadlines[], important_updates: string[], security_alerts[], new_important_emails[], unread_important[]}` |
| GET | `/api/emails/summary` | `date_from`, `date_to`, `category` | `{title, total, by_priority{}, by_security{}, by_category{cat: [{id, subject, priority, summary}]}}` |
| GET | `/api/emails/{id}` | – | `EmailDetail` · `404` |
| PATCH | `/api/emails/{id}` | `{"is_read": true}` | updated `EmailDetail` · `404` |
| POST | `/api/emails/{id}/correct` | `{"category"?: str, "security"?: "Spam"|"Phishing"|"Promotional"|"Legitimate"}` | updated `EmailDetail` |
| POST | `/api/emails/{id}/draft-reply` | `{"intent": "professional"|"accept"|"clarify"|"follow_up"|"decline"|"summary", "instructions": ""}` | `{email_id, intent, subject, to, draft, summary, generator, sent: false, note}` (never sent) |

Categories: Academic, Examination, Assignment, Placement and Internship, Meetings and Events, Administrative,
College Notices, Personal, Promotional, Spam or Unimportant.

### Deadlines and tasks

| Method | Path | Query / body | Returns |
|---|---|---|---|
| GET | `/api/deadlines` | `window` = `upcoming` (default) `| today | tomorrow | week | overdue | completed | verify | all` | `Deadline[]` |
| GET | `/api/deadlines/changes` | – | `[{type, note, old: Deadline, new: Deadline}]` (extensions, postponements, cancellations) |
| PATCH | `/api/deadlines/{id}` | `{"status": "Pending"|"Completed"|"Dismissed"}` | `Deadline` |
| GET | `/api/tasks` | `status` (optional) | `Task[]` |
| GET | `/api/tasks/ranked` | – | `{"items": RankedItem[], "groups": {bucket: RankedItem[]}}` |
| PATCH | `/api/tasks/{id}` | `{"status"?, "title"? (≤300), "deadline"? ISO}` | `Task` |

### Assistant

| Method | Path | Body / query | Returns |
|---|---|---|---|
| POST | `/api/assistant/ask` | `{"question": "1–1000 chars", "session_id": "[A-Za-z0-9_-]{1,64}"}` | `{question, intent, answer, citations: [{email_id, subject, sender, received_at, snippet, score}], evidence: string[], tool_trace: [...], ...}` |
| GET | `/api/assistant/history` | `session_id` | `[{role: "user"|"assistant", content, metadata}]` |
| GET | `/api/assistant/search` | `q` (1–500) | `[{email_id, subject, score, sources, text}]` |
| GET | `/api/assistant/logs` | – | agent tool-call log (debug view) |

`actions[]` may contain buttons for the UI: `add_to_calendar` `{deadline_id}`, `draft_reply` `{email_id}`,
`complete_task` `{task_id}`, and `update_task` `{task_id, status}`. The assistant **never changes a task itself**:
"mark X as done" returns an `update_task` action; call `PATCH /api/tasks/{task_id}` with that status only when
the user clicks it.

Use one `session_id` per chat thread so follow-up questions ("and the one after that?") keep context.
`ask` may take several seconds when an LLM is configured; show a typing indicator.

### Calendar (preview → confirm)

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/api/calendar` | – | `Deadline[]` that have a date (for a month/week view) |
| POST | `/api/calendar/{deadline_id}/prepare` | – | `{duplicate, deadline_id, confirmation_token, title, start, end, timezone, description, source_email{...}, warnings[], calendar_available}` |
| POST | `/api/calendar/{deadline_id}/confirm` | `{"confirmation_token": "..."}` | created event (Google Calendar if enabled, otherwise stored locally) |
| GET | `/api/calendar/{deadline_id}/ics` | – | `text/calendar` file download |

Always show the prepared preview and require a click before calling `confirm`.

### Settings

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/api/settings` | – | `{"preferences": {important_senders[], important_categories[], timezone, briefing_frequency, notify_critical}}` |
| PATCH | `/api/settings` | any subset of `{important_senders: string[] (≤50), important_categories: string[], timezone: IANA name, briefing_frequency: "daily"|"twice"|"weekly"|"off", notify_critical: bool}` | same as GET · `400` on invalid timezone |

### Ops (public)

| Method | Path | Returns |
|---|---|---|
| GET | `/api/health` | `{"status": "ok", "version": "1.1.0", "mode", "llm_provider"}` (liveness) |
| GET | `/api/ready` | `{"status": "ready", "database": "ok"}` or `503` (readiness) |

## 4. Errors, limits and headers

- Errors are `{"detail": "human readable message"}`. Validation errors (`422`) use FastAPI's
  `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` shape.
- Date query params accept `YYYY-MM-DD` or ISO datetimes with or without an offset; values without an offset are
  read in the user's timezone. `date_from > date_to` returns `422`.
- `search` and `sender` match literally (`%` and `_` are not wildcards).
- `401` invalid/expired token · `403` feature disabled · `404` not found · `429` rate limited
  (default 120 requests/min per signed-in user, per IP when anonymous; `Retry-After` header) · `500` `{"detail": "...", "request_id": "..."}`.
- Every response has an `X-Request-ID` header. Show it in error toasts so bug reports can be matched to server logs.
  You may send your own `X-Request-ID` (letters, digits, `-`, `_`, ≤64 chars).
- CORS: the API allows the origins in `MAILMIND_CORS_ORIGINS` (default includes `http://localhost:5173`,
  `http://127.0.0.1:5173` and `http://localhost:8501`) plus `MAILMIND_FRONTEND_URL`. Allowed request headers are
  `Content-Type`, `X-Session-Token`, `X-Request-ID`; exposed response headers are `X-Request-ID`, `Retry-After`.
  No cookies are used.

## 5. Serving the web UI (same origin)

Put the production build of the web UI in `frontend-web/dist/` (or point `MAILMIND_WEB_DIST_DIR` at it).
If `index.html` exists there, the API serves it at `/`: files under `/assets/*` are served as static files,
any other non-`/api/` path falls back to `index.html` (SPA routing). In production this means one origin,
no CORS, and the OAuth callback lands on the same host. In development, run Vite on :5173 and call the API on :8000.
The Docker image builds `frontend-web/` automatically when it contains a `package.json`.

## 6. Changes from the original API

Added in v1.1 (nothing removed or renamed): `GET /api/auth/config`, `POST /api/auth/logout`,
`DELETE /api/auth/account?keep_account=true`, `GET /api/emails/senders`, `PATCH /api/emails/{id}`,
`offset` on `GET /api/emails`, `GET /api/assistant/history`, `GET /api/calendar`, `GET|PATCH /api/settings`,
`GET /api/ready`, `X-Request-ID` header, `request_id` in 500 bodies, Google callback redirect to the web UI.
Fixed: `POST /api/auth/demo` returned 500 when `MAILMIND_SECRET_KEY` was empty; naive dates returned 500;
concurrent syncs returned 500 (a second sync now returns `{"ok": false, "error": "Sync already running..."}`).
Behaviour changes: demo logins are private accounts; `security.suspicious` now matches the dashboard and the old
value moved to `low_risk`; the assistant proposes task changes (`update_task` action) instead of applying them;
`PATCH /api/tasks/{id}` rejects a blank `title` with `422`.

## 7. Stability promise

Fields listed here will not be removed or renamed within v1. New fields may be added, so ignore unknown keys.
Breaking changes will bump the version in `/api/health` and be announced in this file.

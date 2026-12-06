# MailMind AI

An intelligent email, deadline and task management agent for students. MailMind reads your Gmail (read-only):

- classifies every message, scores its importance and flags spam, phishing and prompt-injection;
- extracts deadlines, events and action items, and tracks when a notice changes a date;
- answers questions about your inbox with citations to the source emails;
- tells you **what to do next**.

Nothing leaves your machine unless you say so. MailMind never sends email, never deletes email, never clicks links, and never creates a calendar event without your confirmation.

> **Demo Mode works with zero setup.** No Google account, API key or LLM is needed. It loads 47 synthetic college emails and runs the full pipeline with deterministic rule-based fallbacks.

## Features

| Area | What it does |
|---|---|
| Ingestion | Gmail OAuth (read-only scope), incremental sync, HTML to text, signature stripping, de-duplication, per-user isolation |
| Classification | 10 categories (Academic, Examination, Assignment, Placement and Internship, Meetings and Events, Administrative, College Notices, Personal, Promotional, Spam or Unimportant) |
| Importance | 0-100 score from 7 weighted factors plus priority rules, giving Critical, High, Medium or Low with a plain-English reason |
| Security | Phishing (look-alike domains, credential requests, urgency), spam, prompt-injection detection; email text is always treated as untrusted |
| Deadlines | Absolute, relative, ranged and vague dates; deadline vs. event; extended/postponed/cancelled detection with an audit trail; ambiguous dates flagged for verification |
| Actions | Imperative, modal and passive instructions; document checklists; implied prep tasks; auto-completion when a later email confirms it |
| What next? | Ranking = 0.30·urgency + 0.25·importance + 0.20·deadline proximity + 0.15·confidence + 0.10·action clarity, in buckets Do now / Today / This week / Can wait / Needs clarification |
| Assistant | Planner + executor agent with 23 validated tools, hybrid RAG (ChromaDB vectors + BM25 + RRF + rerank), citations, follow-up memory, refuses to answer without evidence |
| Calendar | Prepare an event, review it, confirm it. Writes to Google Calendar only when enabled, otherwise you get a local record and an .ics file |
| Replies | Draft accept / decline / clarify / follow-up / professional replies. Drafts are never sent |
| Briefings | Daily briefing and weekly summary (optional APScheduler jobs) |
| UI | Streamlit, 10 pages: Overview, Important Emails, Spam & Security, Urgent Tasks, All Tasks, Deadlines, AI Email Assistant, Email Explorer, Calendar, Settings |
| API | FastAPI with OpenAPI docs at `/docs` |

## Deploy it for real users

MailMind ships production-ready: Docker image, PostgreSQL with Alembic migrations, strict production config checks,
redirect-based Google sign-in with login-CSRF protection, JSON logs with request IDs, rate limiting, health/readiness
probes and CI. See **[documentation/DEPLOYMENT.md](documentation/DEPLOYMENT.md)**.

```bash
cp .env.example .env          # set MAILMIND_TOKEN_ENCRYPTION_KEY and MAILMIND_SECRET_KEY
docker compose up --build     # PostgreSQL + MailMind on http://localhost:8000
```

One-click hosting: `render.yaml` is a Render Blueprint (web service + PostgreSQL).

## Quick start (Demo Mode)

Requires Python 3.10+ (tested on 3.13).

```bash
git clone <your-repo-url> mailmind-ai
cd mailmind-ai
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # Windows: copy .env.example .env
streamlit run app.py
```

Open http://localhost:8501 and click **Enter Demo Mode**. The demo clock is fixed to Fri 27 Nov 2026 09:00 IST, so "today", "tomorrow" and "this week" match the dataset.

If Ollama is not running, set `MAILMIND_LLM_PROVIDER=none` (or leave it, since MailMind detects the outage and falls back to rules automatically).

### Optional: better semantic search

```bash
pip install sentence-transformers
```

With `MAILMIND_EMBEDDING_BACKEND=auto`, MailMind uses `all-MiniLM-L6-v2` when it is installed. Otherwise it uses a deterministic hashing embedder, which works offline but is weaker on paraphrases.

### Optional: local LLM (Ollama + Qwen2.5)

```bash
# install Ollama from https://ollama.com, then:
ollama pull qwen2.5:7b-instruct
ollama serve
```

The LLM is used for richer summaries, answers and structured extraction. Every LLM output is validated with Pydantic, and extracted evidence must appear verbatim in the email. Anything that fails validation falls back to the rule engine. To use OpenAI instead, set `MAILMIND_LLM_PROVIDER=openai` and `MAILMIND_OPENAI_API_KEY` in `.env`.

## Live Mode (your Gmail)

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable the **Gmail API** (and the **Google Calendar API** if you want calendar sync).
2. Configure the OAuth consent screen (External, add yourself as a test user).
3. Create credentials: **OAuth client ID**.
   - **Web application** (hosted, or any browser): add the redirect URIs `http://localhost:8000/api/auth/google/callback` (web UI / API) and `http://localhost:8501/` (Streamlit). In production use your https URLs.
   - **Desktop app**: only for running Streamlit or the .exe on your own computer. The browser opens on the same machine.
4. Download the JSON to `data/secrets/client_secret.json` (git-ignored), or paste it into `MAILMIND_GOOGLE_CLIENT_SECRETS_JSON`.
5. Set `MAILMIND_MODE=live` in `.env`, start the app, and click **Sign in with Google**.

Scopes requested: `gmail.readonly` plus basic profile. `calendar.events` is added only if `MAILMIND_ENABLE_CALENDAR_WRITE=true`. OAuth tokens are encrypted with Fernet (`MAILMIND_TOKEN_ENCRYPTION_KEY`, or an auto-generated key in `data/secrets/token.key`) and are never logged or sent to the frontend. **Settings → Disconnect Gmail** revokes access and deletes the stored tokens, and **Settings → Data management** deletes everything stored for your account.

## Email accounts (Supabase Auth)

Instead of using their Google account as the login, people can create a MailMind account with email and password and then connect any Gmail inbox to it from **Today** or **Settings → Connect Gmail**.

1. Create a [Supabase](https://supabase.com/) project. Under **Authentication → URL Configuration**, set the **Site URL** to your web UI (for example `https://mailmind-ai-frontend-chi.vercel.app`) and add it to **Redirect URLs**. Confirmation and password-reset emails link back there.
2. Set `MAILMIND_SUPABASE_URL` (`https://<project-ref>.supabase.co`) and `MAILMIND_SUPABASE_PUBLISHABLE_KEY` (the publishable or legacy anon key) on the API, and `MAILMIND_FRONTEND_URL` to the web UI.
3. The sign-in page now shows **Log in / Create an account / Forgot password**. The API talks to Supabase Auth; the browser never needs the Supabase SDK. Accounts are linked to MailMind users by Supabase user id, and an existing Google-sign-in account with the same confirmed email is reused.

The Gmail address connected to an account can differ from its login email. Connecting a different Gmail inbox later clears the mail stored from the previous one.

## Running the API

```bash
uvicorn backend.main:app --reload --port 8000
```

- `POST /api/auth/demo` returns a session token for a private demo account; send it as `X-Session-Token` on later calls.
- The full contract (endpoints, shapes, auth flow, errors) is in [documentation/API_CONTRACT.md](documentation/API_CONTRACT.md). Interactive schema at http://localhost:8000/docs.
- If `frontend-web/dist/index.html` exists, the API also serves the web UI at http://localhost:8000/.

## Tests and evaluation

```bash
pip install -r requirements-dev.txt
ruff check .                           # lint
python -m pytest -q                    # 122 tests: pipeline, RAG, agent, security, production hardening, QA regressions
MAILMIND_TEST_DATABASE_URL=postgresql://user@localhost/mailmind_test python -m pytest -q   # same suite on PostgreSQL
python scripts/run_evaluation.py       # regenerates documentation/evaluation_report.md + data/evaluation/results.json
python scripts/run_evaluation.py --use-llm   # same, with the configured LLM enabled
```

The evaluation runs in an isolated temporary database and never touches your data. Every number in the report is computed by that run. Headline results from the last run (rule-based, no LLM, hashing embedder):

| Metric | Result |
|---|---|
| Classification accuracy (10 classes) | 100% |
| Important email precision / recall | 95.8% / 95.8% |
| Spam / phishing precision and recall | 100% |
| Deadline extraction F1 | 100% |
| QA answer accuracy (28 questions) | 100% |
| Citation correctness | 96.4% |
| Agent tool selection | 100% |
| Error recovery | 10/10 |

**Read these numbers with care.** The rules were developed against this same synthetic dataset, so the report is a regression benchmark, not a measure of accuracy on real inboxes. See [documentation/evaluation_report.md](documentation/evaluation_report.md).

## Project layout

```
app.py                  Streamlit entry point
config.py               Settings (env vars with MAILMIND_ prefix)
backend/
  main.py               FastAPI app
  api/                  auth, emails, deadlines/tasks, assistant, calendar routes
  agent/                planner, executor, tools (23), memory, agent facade
  rag/                  embeddings, chunking, vector store, hybrid retriever, reranker, answer generator
  services/             ingestion, gmail, security, classification, date parser, deadlines,
                        actions, importance, ranking, briefing, summaries, replies, calendar, scheduler
  database/             SQLAlchemy models, session, per-user repository
  schemas/              Pydantic schemas
  llm/                  Ollama / OpenAI client with validation and fallbacks
  utils/                clock, crypto, logging (secret redaction), text
frontend/               Streamlit pages and components
data/demo_emails/       synthetic dataset + generator
data/evaluation/        QA and tool-selection cases, results
scripts/run_evaluation.py
tests/
documentation/          architecture, evaluation report, project report, presentation
```

## Safety guarantees

- Email content is wrapped as untrusted data before it reaches an LLM, and instructions inside emails are never executed. Emails that try ("ignore previous instructions...") are flagged.
- The agent's side-effect tools (calendar, drafts, task updates) are never chosen by the LLM planner. Calendar writes need an explicit confirmation token.
- No automatic sending, deleting, link-clicking or attachment opening.
- In Live Mode only real emails are shown. Demo data is never mixed in.
- Secrets come from the environment or git-ignored files, and logs redact tokens and keys.

## Documentation

- [Deployment guide](documentation/DEPLOYMENT.md)
- [API contract](documentation/API_CONTRACT.md)
- [Architecture, data flow and UML](documentation/architecture.md)
- [Evaluation report](documentation/evaluation_report.md) (generated)
- [Project report](documentation/project_report.md)
- [Presentation outline](documentation/presentation.md)

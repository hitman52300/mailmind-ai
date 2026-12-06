# Deploying MailMind AI

This guide takes MailMind from a laptop demo to a hosted app that real people can sign in to with Gmail.

| Option | Good for | Effort |
|---|---|---|
| [Docker Compose](#1-docker-compose-any-server-or-your-laptop) | A VPS, a college server, or a production-like test on your laptop | 10 minutes |
| [Render](#2-render-managed-recommended) | A public HTTPS URL with a managed database | 20 minutes |
| [Desktop .exe](../packaging/) | A single user on Windows, no server | Already built |

Whichever you choose, do [Google OAuth setup](#3-google-oauth-setup) once.

## 0. Generate secrets (all options)

```bash
# Encrypts Google tokens at rest. Keep it forever: losing it means every user must reconnect Gmail.
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Signs session tokens. Changing it logs everyone out.
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Put them in `MAILMIND_TOKEN_ENCRYPTION_KEY` and `MAILMIND_SECRET_KEY`. Never commit them.

With `MAILMIND_ENVIRONMENT=production` the app **refuses to start** if a key is missing or weak, the redirect URLs
are not `https://`, the database is SQLite, or CORS is `*`. The error message lists exactly what to fix.

## 1. Docker Compose (any server or your laptop)

```bash
cp .env.example .env        # set the two keys from step 0
docker compose up --build   # PostgreSQL + MailMind on http://localhost:8000
```

- The API container runs `alembic upgrade head` on start, then serves the API **and** the web UI
  (`frontend-web/`, built inside the image) on port 8000. `GET /api/ready` reports database health.
- `docker compose --profile streamlit up` adds the original Streamlit UI on :8501.
- `docker compose --profile ollama up` adds a local LLM. Then run `docker compose exec ollama ollama pull qwen2.5:7b-instruct`
  and set `MAILMIND_LLM_PROVIDER=ollama`.
- `X-Forwarded-For` is trusted only from `FORWARDED_ALLOW_IPS` (default `127.0.0.1`). Behind your own reverse proxy,
  set it to the proxy's IP. Never set `*` while port 8000 is reachable directly, or clients can fake their IP.
- Compose defaults to `MAILMIND_ENVIRONMENT=development` because it runs on plain http://localhost. On a real server,
  put it behind HTTPS (Caddy, nginx, Traefik), set `MAILMIND_ENVIRONMENT=production`, and use https URLs.

Backups: `docker compose exec db pg_dump -U mailmind mailmind > backup.sql`.

## 2. Render (managed, recommended)

1. Push the repository to GitHub.
2. In Render: **New → Blueprint**, pick the repo. `render.yaml` creates a PostgreSQL database and a Docker web
   service with a health check on `/api/ready`, a 1 GB disk for the vector index, and a generated `MAILMIND_SECRET_KEY`.
3. In the service's **Environment** tab, fill in the values marked `sync: false`:
   - `MAILMIND_TOKEN_ENCRYPTION_KEY`: the Fernet key from step 0.
   - `MAILMIND_GOOGLE_CLIENT_SECRETS_JSON`: paste the whole OAuth client JSON (step 3).
   - `MAILMIND_GOOGLE_REDIRECT_URI`: `https://<service>.onrender.com/api/auth/google/callback`
   - `MAILMIND_UI_BASE_URL` and `MAILMIND_CORS_ORIGINS`: `https://<service>.onrender.com`
   - `MAILMIND_SUPABASE_URL` and `MAILMIND_SUPABASE_PUBLISHABLE_KEY`: turn on email + password accounts
     (Supabase Auth). In Supabase, set **Authentication → URL Configuration → Site URL** to the web UI.
   - Optional: `MAILMIND_ALLOWED_EMAILS` to restrict who can sign in, and `MAILMIND_LLM_PROVIDER=openai` with
     `MAILMIND_OPENAI_API_KEY` for LLM summaries and answers.
4. Deploy. Check `https://<service>.onrender.com/api/health`.

Notes:
- The image runs one uvicorn worker per instance. `render.yaml` sets `FORWARDED_ALLOW_IPS=*` because on Render only
  Render's proxy can reach the container, so the rate limiter sees real client IPs. Signed-in users are rate-limited
  per account. To scale, add instances rather than workers.
- If you skip the disk, the vector index is rebuilt from the database on first use after each deploy.
- Render's free web services sleep when idle. The first request after a sleep takes about 30 seconds.

## 3. Google OAuth setup

1. Open [Google Cloud Console](https://console.cloud.google.com/), create a project, and enable the **Gmail API**
   (also the **Google Calendar API** if you set `MAILMIND_ENABLE_CALENDAR_WRITE=true`).
2. **OAuth consent screen**: choose External, fill in the app name and support email, and add the scopes `openid`,
   `userinfo.email`, `userinfo.profile` and `gmail.readonly`. Under **Test users**, add every Google account that will sign in.
3. **Credentials → Create credentials → OAuth client ID → Web application**. Add these as authorised redirect URIs:
   - `https://<your-host>/api/auth/google/callback` (web UI and API sign-in)
   - `https://<your-host>/` only if you also expose the Streamlit UI there (it returns to `MAILMIND_UI_BASE_URL`)
   - for local testing: `http://localhost:8000/api/auth/google/callback` and `http://localhost:8501/`
4. Download the JSON. Either save it as `data/secrets/client_secret.json` or paste it into
   `MAILMIND_GOOGLE_CLIENT_SECRETS_JSON`.

> **Google verification.** `gmail.readonly` is a *restricted* scope. While the app is in "Testing", up to
> 100 test users you add by hand can sign in, which is enough for a project demo or a small pilot. To open it to
> anyone, Google requires app verification plus an independent security assessment (CASA), which takes weeks
> and costs money. Plan for this before a public launch.

A *Desktop app* OAuth client still works for the local Streamlit app and the .exe. It opens the browser on the
same machine, so it cannot be used on a server.

## 4. Operating it

| Concern | How |
|---|---|
| Health | `GET /api/health` (liveness), `GET /api/ready` (database reachable, returns 503 otherwise) |
| Logs | JSON lines on stdout (`MAILMIND_LOG_FORMAT=json`). Each request logs method, path, status and duration with an `X-Request-ID`; secrets and tokens are redacted |
| Errors | 500 responses include `request_id`. Search the logs for it |
| Schema changes | `alembic revision --autogenerate -m "..."`, commit the file, and deploy. Migrations run on start |
| Secrets rotation | `MAILMIND_SECRET_KEY` can be rotated any time (users sign in again). Do not rotate `MAILMIND_TOKEN_ENCRYPTION_KEY` without re-encrypting stored tokens |
| User data | Users can disconnect Gmail (revokes the Google token) and delete all their data from Settings or with `DELETE /api/auth/account?confirm=true` |
| Demo visitors | Each demo login gets a private throwaway account, deleted automatically after the session lifetime. Turn the demo off with `MAILMIND_ENABLE_DEMO=false` |
| Abuse | Per-user and per-IP rate limit (`MAILMIND_RATE_LIMIT_PER_MINUTE`); demo logins limited to 5/min per IP and 30/min per server (`MAILMIND_DEMO_LOGINS_*`); at most 200 live demo accounts; optional `MAILMIND_ALLOWED_EMAILS` allow-list |
| Browser security | The web UI is served with a strict Content-Security-Policy (same-origin scripts only, no remote images, no framing), plus HSTS in production |

## 5. Pre-launch checklist

- [ ] `MAILMIND_ENVIRONMENT=production` and the app starts (all config checks pass)
- [ ] HTTPS on every URL; OAuth redirect URIs match exactly
- [ ] PostgreSQL with automated backups
- [ ] `MAILMIND_TOKEN_ENCRYPTION_KEY` stored in a password manager as well as the host
- [ ] Test users added on the consent screen (or Google verification complete)
- [ ] `/docs` disabled (default in production) unless you want the API browsable
- [ ] CI green on the commit you deploy
- [ ] Privacy notice for users: what is stored (email text, extracted tasks), where, and how to delete it

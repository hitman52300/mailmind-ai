# MailMind web frontend

A React + TypeScript single-page app for MailMind AI. It talks to the FastAPI backend in this repo
(`backend/`) using the API described in `API_CONTRACT.md`.

## Screens

| Route | What it shows |
|---|---|
| `#/` Today | The recommendation, inbox figures, what to do next, critical notices, upcoming dates, changed dates, mail awaiting a reply |
| `#/inbox`, `#/important` | Mail list with search, category and priority filters, and a reading pane: summary, why it was ranked, extracted dates and tasks, security verdict, original text, reply drafting and label correction |
| `#/tasks` | Ranked tasks grouped into Do now / Today / This week / Needs clarification / Can wait, plus completed and dismissed |
| `#/deadlines` | Agenda of deadlines and events with the source sentence, add-to-calendar (preview then confirm), .ics download, and a log of changed dates |
| `#/assistant` | Questions about your mail, answered with numbered sources |
| `#/security` | Phishing, spam and promotions with the reasons they were flagged |
| `#/settings` | Account, Gmail connection, preferences, system status, sign out, delete data |
| `#/auth/callback` | Landing page for Google sign-in |

## Develop

```bash
# terminal 1, from the repo root
uvicorn backend.main:app --reload --port 8000

# terminal 2
cd frontend-web
npm install
npm run dev          # http://localhost:5173, /api is proxied to :8000
```

Set `MAILMIND_API_URL` to proxy to a different API while developing.

## Build and serve

```bash
cd frontend-web
npm ci
npm run build        # writes frontend-web/dist
```

When `frontend-web/dist/index.html` exists, the FastAPI app serves the UI at `/` on the same origin as the API,
so no CORS setup is needed. The Docker image runs this build automatically.

If the UI is hosted somewhere else, build it with `VITE_API_BASE=https://your-api.example.com` and add that
origin to `MAILMIND_CORS_ORIGINS` / `MAILMIND_FRONTEND_URL` on the API.

## Notes

- Routing uses the URL hash (`#/inbox/12`) so any static host works without rewrite rules.
- The session token is kept in `sessionStorage` and sent as `X-Session-Token`. A 401 returns you to sign-in.
- Email content is untrusted. It is always rendered as plain text, links in phishing or suspicious mail are shown
  but not clickable, and nothing is sent, deleted or added to a calendar without an explicit click.
- Fonts (Source Serif 4, IBM Plex Sans and Mono) are bundled, so the app works offline.
- Light and dark themes follow the operating system setting. Layout adapts down to phone widths.

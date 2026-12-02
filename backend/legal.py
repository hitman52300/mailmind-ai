"""Public pages Google's OAuth verification needs: a homepage (/about), a privacy policy (/privacy)
and terms of service (/terms).

They are rendered on the server (plain HTML, no JavaScript) so Google's reviewers and automated
checks can read them without signing in. The text is filled from settings, so the operator's
name, contact email and AI provider shown to users always match how this server is configured.
"""
from __future__ import annotations

from html import escape

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from config import get_settings
from backend.services.gmail_service import CALENDAR_EVENTS, GMAIL_READONLY

router = APIRouter(include_in_schema=False)

POLICY_URL = "https://developers.google.com/terms/api-services-user-data-policy"
PERMISSIONS_URL = "https://myaccount.google.com/connections"

_STYLE = """
:root{color-scheme:light dark;--ink:#1d1d1b;--ink2:#55534e;--rule:#dedbd2;--bg:#fbfaf7;--accent:#2f5d50}
@media (prefers-color-scheme:dark){:root{--ink:#ecebe6;--ink2:#a9a69d;--rule:#3a3935;--bg:#171715;--accent:#8fc4b3}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:16px/1.6 "IBM Plex Sans",system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:760px;margin:0 auto;padding:40px 22px 64px}
header.top{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap;
padding-bottom:16px;border-bottom:1px solid var(--rule);margin-bottom:28px}
header.top a.brand{font-weight:600;font-size:18px;color:var(--ink);text-decoration:none}
nav a{margin-left:16px;color:var(--ink2)}nav a:first-child{margin-left:0}
h1{font-size:30px;line-height:1.25;margin:0 0 6px}h2{font-size:20px;margin:34px 0 8px}h3{font-size:16px;margin:20px 0 4px}
p.meta{color:var(--ink2);margin:0 0 24px;font-size:14px}a{color:var(--accent)}
.callout{border-left:3px solid var(--accent);padding:10px 16px;margin:20px 0;background:rgba(127,127,127,.07)}
table{border-collapse:collapse;width:100%;font-size:14px;margin:12px 0}
th,td{border:1px solid var(--rule);padding:8px 10px;text-align:left;vertical-align:top}
code{font-size:13px}.btn{display:inline-block;padding:10px 18px;border-radius:6px;background:var(--accent);
color:var(--bg);text-decoration:none;font-weight:600}
footer{margin-top:48px;padding-top:16px;border-top:1px solid var(--rule);color:var(--ink2);font-size:14px}
"""


def _ctx() -> dict[str, str]:
    s = get_settings()
    app = s.app_name
    operator = s.legal_operator_name or f"the {app} team"
    email = s.support_email or ""
    contact = f'<a href="mailto:{escape(email)}">{escape(email)}</a>' if email else \
        "the contact address shown on the Google sign-in screen"
    return {"app": escape(app), "operator": escape(operator), "contact": contact,
            "effective": escape(s.legal_effective_date), "jurisdiction": escape(s.legal_jurisdiction)}


def _page(title: str, body: str) -> HTMLResponse:
    c = _ctx()
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · {c['app']}</title>
<meta name="description" content="{c['app']} reads your Gmail inbox with read-only access and turns it into deadlines, tasks and a daily brief.">
<link rel="icon" href="/favicon.svg"><style>{_STYLE}</style></head>
<body><main>
<header class="top"><a class="brand" href="/about">{c['app']}</a>
<nav><a href="/about">About</a><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/">Open the app</a></nav></header>
{body}
<footer>{c['app']} is operated by {c['operator']}. Contact: {c['contact']}.<br>
<a href="/about">About</a> · <a href="/privacy">Privacy policy</a> · <a href="/terms">Terms of service</a></footer>
</main></body></html>"""
    return HTMLResponse(html, headers={"Cache-Control": "public, max-age=600"})


def _ai_paragraph() -> str:
    s = get_settings()
    if s.llm_provider == "openai":
        host = escape(s.openai_base_url.split("/")[2] if "//" in s.openai_base_url else s.openai_base_url)
        return (f"<p>To write summaries, reply drafts and answers to your questions, the text of the relevant emails "
                f"is sent to our AI model provider over an encrypted connection (<code>{host}</code>, OpenAI API). "
                "It is sent only to produce the result you asked for. Under the provider's API terms this data is "
                "not used to train their models. We do not send your data to any other AI service.</p>")
    if s.llm_provider == "ollama":
        return ("<p>Summaries, reply drafts and answers are produced by an AI model that runs on our own server. "
                "Your emails are not sent to any third-party AI service.</p>")
    return ("<p>Classification, summaries, deadlines and answers are produced by rule-based software that runs on our "
            "own server. Your emails are not sent to any third-party AI service.</p>")


@router.get("/about", response_class=HTMLResponse)
def about() -> HTMLResponse:
    c = _ctx()
    body = f"""
<h1>{c['app']}: your inbox, turned into a plan</h1>
<p class="meta">An email assistant for students and staff.</p>
<p>{c['app']} connects to your Gmail account with <strong>read-only</strong> access and does the reading for you.
It sorts your mail, finds deadlines and tasks buried in long messages, warns you about phishing, and tells you what
needs your attention today.</p>
<p><a class="btn" href="/">Open {c['app']}</a></p>
<h2>What it does</h2>
<ul>
<li><strong>Today brief</strong>: a short summary of what is due and what changed since you last looked.</li>
<li><strong>Important mail first</strong>: each email gets a category and a priority, with the reasons shown.</li>
<li><strong>Deadlines and tasks</strong>: dates, submissions and to-dos are pulled out of your emails into one list.</li>
<li><strong>Ask your inbox</strong>: ask a question in plain words ("when is the project review?") and get an answer with
links to the emails it came from.</li>
<li><strong>Phishing and spam warnings</strong>: suspicious senders and links are flagged. Links are never opened for you.</li>
<li><strong>Calendar (optional)</strong>: if you turn it on, a deadline is added to your Google Calendar only after you
confirm that event.</li>
</ul>
<h2>How it uses your Google data</h2>
<p>{c['app']} asks Google for permission to read your email (<code>gmail.readonly</code>) and, if you turn on calendar
events, to add events you confirm (<code>calendar.events</code>). It never sends, deletes, archives or changes your mail.
Your data is used only to show you these features. It is never sold, never used for advertising, and never used to
train general AI models. You can disconnect Gmail or delete everything at any time in Settings.</p>
<p>The full details are in our <a href="/privacy">privacy policy</a>.</p>
<div class="callout">{c['app']}'s use and transfer to any other app of information received from Google APIs will adhere
to the <a href="{POLICY_URL}">Google API Services User Data Policy</a>, including the Limited Use requirements.</div>
"""
    return _page("About", body)


@router.get("/privacy", response_class=HTMLResponse)
def privacy() -> HTMLResponse:
    c = _ctx()
    s = get_settings()
    calendar_row = ""
    if s.enable_calendar_write:
        calendar_row = f"""<tr><td><code>{CALENDAR_EVENTS}</code><br>(only if you turn on calendar events)</td>
<td>Create an event in your Google Calendar for a deadline, only after you confirm that event.</td>
<td>We do not read your other events. We only look up events that {c['app']} itself created, and store their IDs, so the same deadline is never added twice.</td></tr>"""
    body = f"""
<h1>Privacy policy</h1>
<p class="meta">Effective {c['effective']}</p>
<p>This policy explains what {c['app']} ("we", "us") collects when you use it, why, and the choices you have.
{c['app']} is operated by {c['operator']}. If you have a question, contact {c['contact']}.</p>

<div class="callout"><strong>Google user data.</strong> {c['app']}'s use and transfer to any other app of information
received from Google APIs will adhere to the <a href="{POLICY_URL}">Google API Services User Data Policy</a>, including
the Limited Use requirements.</div>

<h2>1. The Google data we access</h2>
<p>When you choose "Sign in with Google", Google asks you to allow the permissions below. We ask only for what the
features need.</p>
<table><tr><th>Permission</th><th>What we use it for</th><th>What we keep</th></tr>
<tr><td>Your name, email address and profile picture (<code>openid</code>, <code>userinfo.email</code>,
<code>userinfo.profile</code>)</td><td>Create your account and show who is signed in.</td><td>Name and email address.</td></tr>
<tr><td>Read your email (<code>{GMAIL_READONLY}</code>)</td>
<td>Read messages from the last {s.gmail_initial_sync_days} days, then new messages as they arrive, so we can sort them,
find deadlines and tasks, write summaries, answer your questions about your inbox and warn you about phishing.</td>
<td>Sender, recipients, subject, date, the message text, the names, types and sizes of attachments, and the results
we work out (category, priority, summary, deadlines, tasks, risk warnings). We do not download or open attachments.</td></tr>
{calendar_row}
</table>
<p>We never send, delete, archive, label or change your email. We never read your contacts, Drive files or any other
Google data.</p>

<h2>2. How we use your data</h2>
<p>We use your Google data only to provide and improve the features you see in {c['app']}: the Today brief, the inbox
with categories and priorities, deadlines and tasks, inbox search and questions, reply suggestions, phishing warnings
and, if you turn it on, calendar events. We do not use it for anything else.</p>
<p>We do <strong>not</strong>:</p>
<ul>
<li>sell your data, or share it with advertisers, data brokers or information resellers;</li>
<li>use your data to show you ads, including retargeting or personalised ads;</li>
<li>use your data to decide whether you are creditworthy or for lending;</li>
<li>use your Google data, or anything derived from it, to develop, improve or train generalised or non-personalised
AI or machine-learning models.</li>
</ul>

<h2>3. AI processing</h2>
{_ai_paragraph()}

<h2>4. Who can see your data</h2>
<p>Only you can see your emails and results in {c['app']}. Our staff do not read your emails. A person may look at
specific data only if you ask us to and agree to it (for example to fix a problem you report), if it is needed to
investigate abuse or a security incident, or if the law requires it.</p>
<p>We share data only with the service providers that run {c['app']} for us, under contracts that require them to
protect it and use it only for us: our cloud hosting and database provider (which stores the data in encrypted form)
and, where section 3 says so, our AI model provider. We may also disclose data if the law requires it, or as part of a
merger or sale of the service, in which case the new owner must follow this policy and you will be told first.</p>

<h2>5. How we protect your data</h2>
<ul>
<li>All traffic between your browser, our servers and Google is encrypted with HTTPS/TLS.</li>
<li>Google access tokens are encrypted (Fernet, AES-128 with HMAC) before they are stored, and are never shown in the
app or written to logs.</li>
<li>Each account's data is kept separate, and every request is checked against the signed-in account.</li>
<li>Our logs record technical events (for example "sync finished") but not the content of your emails.</li>
</ul>

<h2>6. How long we keep data, and how to delete it</h2>
<p>We keep your data while your account exists, so the app can show it to you. You are in control:</p>
<ul>
<li><strong>Disconnect Gmail</strong> (Settings): we revoke our access at Google straight away and stop reading new mail.</li>
<li><strong>Delete my MailMind data</strong> (Settings): removes every stored email, result and search index for your account.</li>
<li><strong>Delete my account</strong> (Settings): removes all of the above and your account itself.</li>
<li>You can also remove {c['app']}'s access from your <a href="{PERMISSIONS_URL}">Google Account permissions page</a>.
The next time we try to read your mail we will stop and ask you to reconnect.</li>
</ul>
<p>Deletion from our live database happens immediately. Encrypted backups kept by our hosting provider are overwritten
within 30 days. If you cannot sign in, email {c['contact']} and we will delete your data within 30 days of verifying
that the request is yours.</p>

<h2>7. Cookies</h2>
<p>We use one short-lived cookie during Google sign-in to protect it against forgery, and we keep your session in your
browser's session storage, which is cleared when you close the tab. We do not use advertising or tracking cookies.</p>

<h2>8. Children</h2>
<p>{c['app']} is not meant for children under 13 (or the minimum age in your country), and we do not knowingly collect
their data.</p>

<h2>9. Your rights</h2>
<p>You can ask to see, correct or delete your data, or ask how it is used, by emailing {c['contact']}. Depending on where
you live (for example under India's Digital Personal Data Protection Act or the EU GDPR) you may have further rights,
and you can complain to your data protection authority.</p>

<h2>10. Changes to this policy</h2>
<p>If we change how we use Google data, we will update this page and tell you in the app before the change takes
effect, and ask for your consent again where required.</p>
"""
    return _page("Privacy policy", body)


@router.get("/terms", response_class=HTMLResponse)
def terms() -> HTMLResponse:
    c = _ctx()
    body = f"""
<h1>Terms of service</h1>
<p class="meta">Effective {c['effective']}</p>
<p>These terms apply when you use {c['app']}, operated by {c['operator']}. By signing in you agree to them. If you do not
agree, do not use {c['app']}.</p>

<h2>1. The service</h2>
<p>{c['app']} reads your Gmail inbox with your permission and shows you summaries, priorities, deadlines, tasks,
answers and security warnings. It is a helper, not a replacement for reading important emails yourself.</p>

<h2>2. Your account</h2>
<p>You must use your own Google account, or one you are authorised to use, and keep your device secure. You can stop
using {c['app']} and delete your data at any time from Settings.</p>

<h2>3. Acceptable use</h2>
<p>Do not use {c['app']} to break the law, to access someone else's mail without permission, to attack or overload the
service, or to try to get around its security.</p>

<h2>4. Your data</h2>
<p>Your emails stay yours. We use them only as described in our <a href="/privacy">privacy policy</a>, and our use of
Google data follows the <a href="{POLICY_URL}">Google API Services User Data Policy</a>, including the Limited Use
requirements.</p>

<h2>5. AI results can be wrong</h2>
<p>Summaries, priorities, extracted deadlines, phishing warnings and answers are generated automatically and can be
incomplete or wrong. Always check the original email before you rely on a date or act on a message. {c['app']} never
sends email or opens links for you.</p>

<h2>6. Availability and changes</h2>
<p>We provide {c['app']} "as is" and may change, pause or stop it. If we plan to shut it down we will try to tell you in
advance so you can export what you need.</p>

<h2>7. Liability</h2>
<p>To the extent the law allows, we are not liable for missed deadlines, lost data or other indirect losses that result
from using {c['app']}. Nothing in these terms limits rights you have by law that cannot be limited.</p>

<h2>8. Ending use</h2>
<p>You can stop at any time. We may suspend accounts that break these terms. When an account is closed its data is
deleted as described in the privacy policy.</p>

<h2>9. Law</h2>
<p>These terms are governed by the laws of {c['jurisdiction']}.</p>

<h2>10. Contact</h2>
<p>Questions about these terms: {c['contact']}.</p>
"""
    return _page("Terms of service", body)

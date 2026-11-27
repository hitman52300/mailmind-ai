"""Modules E and L: importance score (0-100) and priority with human-readable reasons.

Seven factors, each normalised to 0-100:

=====================  ======  ===============================================
factor                 weight  meaning
=====================  ======  ===============================================
sender_relevance        0.15   institution / faculty / placement / personal / bulk
content_relevance       0.20   how much the category usually matters to a student
urgency                 0.15   urgency wording that is *not* marketing
action_required         0.15   mandatory vs optional tasks found in the email
deadline_proximity      0.20   nearest active deadline or event
consequence             0.10   penalties for ignoring (late fee, not allowed ...)
new_opportunity         0.05   offers, shortlists, revised notices
=====================  ======  ===============================================

Priority rules (explainable, applied in order):
* Spam/phishing -> "Spam/Suspicious" level, priority Low (user preferences can never override this)
* Promotional   -> Low (marketing "urgent" wording is ignored)
* Critical: mandatory action/attendance with a deadline or event within 96 hours
  in an academic, placement or administrative email, or score >= 75
* High: score >= 50, or a mandatory action in a high-relevance category
* Medium: score >= 28 or any action requested
* Low: everything else
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from config import get_settings
from backend.schemas.deadline_schema import ExtractedDeadline, ExtractedTask
from backend.schemas.email_schema import ImportanceResult, SecurityResult
from backend.utils.text import parse_sender

WEIGHTS = {"sender_relevance": 0.15, "content_relevance": 0.20, "urgency": 0.15, "action_required": 0.15,
           "deadline_proximity": 0.20, "consequence": 0.10, "new_opportunity": 0.05}
CATEGORY_RELEVANCE = {"Examination": 88, "Placement and Internship": 82, "Assignment": 80, "Academic": 72,
                      "Administrative": 62, "Meetings and Events": 52, "College Notices": 35, "Personal": 45,
                      "Promotional": 8, "Spam or Unimportant": 0}
HIGH_RELEVANCE = {"Examination", "Placement and Internship", "Assignment", "Academic", "Administrative", "Meetings and Events"}
URGENCY = re.compile(r"\b(urgent|immediately|asap|mandatory|compulsory|last date|deadline|at the earliest|"
                     r"must|required|on time|without fail|today|tomorrow)\b", re.I)
CONSEQUENCE = re.compile(r"\b(will not be allowed|not be allowed|detained|penalty|late fee|late fine|fine of|fine\b|rejected|"
                         r"not be accepted|marked absent|not be eligible|not eligible|disqualified|cancellation|debarred|"
                         r"below the required)\b", re.I)
OPPORTUNITY = re.compile(r"\b(selected|shortlisted|offer|opportunity|hiring|applications? (are )?open|registration open|"
                         r"revised|postponed|extended|rescheduled|moved to|congratulations)\b", re.I)


def _sender_relevance(sender: str, category: str, prefs_senders: list[str]) -> tuple[float, str]:
    name, addr, domain = parse_sender(sender)
    trusted = get_settings().trusted_domain_list
    if any(p and (p.lower() in addr) for p in prefs_senders):
        return 95, "you marked this sender as important"
    is_trusted = any(domain == t or domain.endswith("." + t) for t in trusted)
    if is_trusted and re.search(r"exam|placement|tpo|tpc|hod|registrar|accounts|advisor|coe", addr):
        return 88, f"official {name or domain} address"
    if is_trusted and re.search(r"^(prof|dr)\.?\s|professor", name, re.I):
        return 82, f"faculty member ({name})"
    if is_trusted:
        return 70, "institution address"
    if re.match(r"^(no-?reply|newsletter|offers?|digest|notifications?|marketing)@", addr):
        return 10, "bulk/automated sender"
    if re.search(r"^(hr|careers|campus|recruit|talent)", addr) or category == "Placement and Internship":
        return 65, "recruiter/company address"
    return 55, "individual sender"


def _proximity(deadlines: list[ExtractedDeadline], tasks: list[ExtractedTask], now: datetime) -> tuple[float, Optional[float]]:
    dates = [d.deadline for d in deadlines if d.deadline and d.change_type != "cancelled"]
    dates += [t.deadline for t in tasks if t.deadline and t.mandatory]
    future = [(d - now).total_seconds() / 3600 for d in dates if d >= now]
    if not future:
        return (10.0 if dates else 0.0), None
    h = min(future)
    score = 100 if h <= 24 else 90 if h <= 72 else 80 if h <= 96 else 60 if h <= 168 else 45 if h <= 240 else 30 if h <= 336 else 15
    return float(score), h


def score_email(*, sender: str, subject: str, body: str, category: str, security: SecurityResult,
                deadlines: list[ExtractedDeadline], tasks: list[ExtractedTask], now: datetime,
                important_senders: Optional[list[str]] = None, important_categories: Optional[list[str]] = None,
                is_cancellation: bool = False) -> ImportanceResult:
    text = f"{subject}\n{body}"
    reasons: list[str] = []

    if security.label in ("Spam", "Phishing"):
        return ImportanceResult(score=2, priority="Low", level="Spam/Suspicious",
                                reasons=[f"Flagged as {security.label} by security checks"] + security.reasons[:3],
                                factors={k: 0.0 for k in WEIGHTS}, required_action="Do not act on this email.")

    sender_score, sender_reason = _sender_relevance(sender, category, important_senders or [])
    content = float(CATEGORY_RELEVANCE.get(category, 40))
    if important_categories and category in important_categories:
        content = max(content, 90)
        reasons.append(f"you marked {category} as an important category")
    mandatory = [t for t in tasks if t.mandatory]
    optional = [t for t in tasks if not t.mandatory]
    action = 85.0 if mandatory else 40.0 if optional else 0.0
    proximity, hours = _proximity(deadlines, tasks, now)
    urgency_hits = sorted({m.group(0).lower() for m in URGENCY.finditer(text)})
    urgency = min(100.0, 25.0 * len(urgency_hits)) if security.label != "Promotional" else 0.0
    if hours is not None and hours <= 48:
        urgency = max(urgency, 80.0)
    consequence_hits = sorted({m.group(0).lower() for m in CONSEQUENCE.finditer(text)})
    consequence = min(100.0, 50.0 * len(consequence_hits))
    opp_hits = sorted({m.group(0).lower() for m in OPPORTUNITY.finditer(text)})
    new_opp = min(100.0, 40.0 * len(opp_hits))
    factors = {"sender_relevance": sender_score, "content_relevance": content, "urgency": urgency, "action_required": action,
               "deadline_proximity": proximity, "consequence": consequence, "new_opportunity": new_opp}
    score = round(sum(WEIGHTS[k] * v for k, v in factors.items()))

    if security.label == "Promotional":
        score = min(score, 20)
        reasons.append("promotional/newsletter content" + (" - its 'urgent' wording is marketing, not a real deadline"
                                                           if re.search(r"urgent|ends tonight|last chance", text, re.I) else ""))
    if is_cancellation:
        score = min(score, 45)
        reasons.append("announces a cancellation (no action needed)")

    # reasons
    reasons.insert(0, f"Sender: {sender_reason}")
    reasons.append(f"Category {category} (relevance {int(content)}/100)")
    if mandatory:
        reasons.append(f"requires action: {mandatory[0].title}" + (f" (+{len(mandatory) - 1} more)" if len(mandatory) > 1 else ""))
    elif optional:
        reasons.append(f"optional action: {optional[0].title}")
    if hours is not None:
        when = f"{hours:.0f} hours" if hours < 48 else f"{hours / 24:.1f} days"
        reasons.append(f"nearest deadline/event in {when}")
    if consequence_hits:
        reasons.append("consequence if ignored: " + ", ".join(consequence_hits[:3]))
    if opp_hits:
        reasons.append("new opportunity or update: " + ", ".join(opp_hits[:3]))

    # priority rules
    critical_window = hours is not None and hours <= 96
    actionable = bool(mandatory) or any(d.kind == "event" and d.action_required for d in deadlines if d.deadline)
    if security.label == "Promotional":
        priority = "Low"
    elif category in HIGH_RELEVANCE and actionable and critical_window and not is_cancellation:
        priority = "Critical"
        reasons.append("Critical: required action or attendance within 4 days")
    elif score >= 75 and category != "Personal":
        priority = "Critical"
    elif opp_hits and any(re.search(r"selected|offer|congratulations", h) for h in opp_hits) and \
            any(t.action_type == "Reply" for t in mandatory) and category == "Placement and Internship":
        priority = "Critical"
        reasons.append("Critical: an offer/selection needs your confirmation")
    elif (score >= 50 or (mandatory and category in HIGH_RELEVANCE and (hours is None or hours <= 336))) \
            and category != "Personal" and not (category == "Meetings and Events" and (hours is None or hours > 168)):
        priority = "High"
    elif score >= 28 or tasks:
        priority = "Medium"
    else:
        priority = "Low"
    if category == "Personal" and priority in ("Critical", "High") and not consequence_hits:
        priority = "Medium"

    needs_reply = any(t.action_type == "Reply" for t in mandatory)
    required = "; ".join(t.title for t in mandatory[:3]) or ("Optional: " + optional[0].title if optional else "")
    return ImportanceResult(score=int(max(0, min(100, score))), priority=priority, level=priority, reasons=reasons,
                            factors={k: round(v, 1) for k, v in factors.items()}, required_action=required,
                            needs_reply=needs_reply)

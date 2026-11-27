"""Module C: email classification (rule-based signals + semantic similarity + optional LLM).

Scoring per category = weighted keyword hits (subject counts double) + sender
hints + cosine similarity to a category prototype description. The security
verdict from Module K is applied first: spam/phishing go to "Spam or
Unimportant", while legitimate newsletters stay "Promotional" (promotions are
never treated as spam automatically).
"""
from __future__ import annotations

import re
from functools import lru_cache

from backend.llm.client import LLMResponseError, LLMUnavailable, get_llm, wrap_untrusted
from backend.rag.embeddings import cosine, get_embedder
from backend.schemas.email_schema import CATEGORIES, ClassificationResult, LLMClassification, SecurityResult
from backend.utils.text import parse_sender
from backend.utils.logging_config import get_logger

log = get_logger("classification")

KEYWORDS: dict[str, list[tuple[str, float]]] = {
    "Examination": [(r"\bexam(ination)?s?\b", 2.5), (r"\bhall ticket\b", 3), (r"\bviva\b", 3), (r"\btimetable\b", 1.5),
                    (r"\bcontroller of examinations\b", 3), (r"\bend semester\b", 1.5), (r"\binternal assessment\b", 1.5),
                    (r"\bquestion paper\b", 2), (r"\bmid ?term\b", 2)],
    "Assignment": [(r"\bassignment\b", 3), (r"\blab record\b", 3), (r"\bsubmit\b[^.]{0,40}\b(lms|pdf|record)\b", 2),
                   (r"\bhomework\b", 3), (r"\blate submissions?\b", 1.5), (r"\bproblem set\b", 2)],
    "Placement and Internship": [(r"\bplacement\b", 2.5), (r"\binternship\b", 3), (r"\bintern\b", 2.5),
                                 (r"\bcampus (drive|recruitment)\b", 3), (r"\binterview\b", 2), (r"\bshortlisted\b", 2),
                                 (r"\boffer( letter)?\b", 1.5), (r"\bresume\b", 1), (r"\bhiring\b", 1.5), (r"\bstipend\b", 2),
                                 (r"\bcareers?\b", 1), (r"\btpo\b", 2), (r"\brecruit", 1.5)],
    "Academic": [(r"\bproject\b", 1.5), (r"\bsynopsis\b", 3), (r"\battendance\b", 2.5), (r"\bsyllabus\b", 2),
                 (r"\blecture notes?\b", 1.5), (r"\bproject guide\b", 2), (r"\bliterature survey\b", 2),
                 (r"\bclass advisor\b", 2), (r"\bcondonation\b", 2), (r"\bcourse\b", 0.5), (r"\bdetained\b", 1.5)],
    "Meetings and Events": [(r"\bmeeting\b", 2.5), (r"\bworkshop\b", 3), (r"\bseminar\b", 2.5), (r"\bguest lecture\b", 3),
                            (r"\bhackathon\b", 3), (r"\bfest\b", 2), (r"\btalk\b", 1.5), (r"\bwebinar\b", 2.5),
                            (r"\bvolunteers?\b", 1.5), (r"\bcamp\b", 1), (r"\bauditorium\b", 1), (r"\bparticipation\b", 1)],
    "Administrative": [(r"\bfee\b", 2), (r"\bpayment\b", 1.5), (r"\btuition\b", 2), (r"\bhostel\b", 2.5),
                       (r"\blibrary\b", 2.5), (r"\bscholarship\b", 3), (r"\baccounts section\b", 2), (r"\bportal accounts?\b", 1),
                       (r"\bpassword policy\b", 2), (r"\bid card\b", 1), (r"\bnoc\b", 1), (r"\bwarden\b", 2), (r"\bfine\b", 1)],
    "College Notices": [(r"\bnotice\b", 2), (r"\bcampus (will remain )?closed\b", 3), (r"\bholiday\b", 2),
                        (r"\bregistrar\b", 2), (r"\bnewsletter\b", 1.5), (r"\bfoundation day\b", 2),
                        (r"\ball students and staff\b", 2), (r"\bcirculars?\b", 2)],
    "Personal": [(r"\b(mom|dad|papa|beta|love)\b", 2.5), (r"\bhey\b", 1), (r"\bweekend\b", 1), (r"\bthanks!\b", 1),
                 (r"\bnotes\b", 1), (r"\bcan you\b", 1), (r"\bbirthday\b", 2), (r"\bhome\b", 0.5)],
    "Promotional": [(r"\bunsubscribe\b", 3), (r"\b\d{1,2}% off\b", 3), (r"\bsale\b", 2), (r"\bdeals?\b", 2),
                    (r"\bpremium\b", 2), (r"\bnewsletter\b", 2), (r"\bjob alerts?\b", 2), (r"\bsaved search\b", 2),
                    (r"\bdiscount\b", 2), (r"\bsubscribed\b", 2)],
    "Spam or Unimportant": [(r"\blottery\b", 3), (r"\byou have won\b", 3), (r"\bwork from home\b", 2)],
}
SENDER_HINTS: dict[str, list[str]] = {
    "Examination": ["examcell", "exam", "coe"],
    "Placement and Internship": ["placement", "tpo", "tpc", "careers", "hr@", "campus@", "recruit"],
    "Administrative": ["accounts", "hostel", "library", "scholarship", "it-support", "admin", "fees"],
    "College Notices": ["registrar", "principal", "notice"],
    "Meetings and Events": ["innovation", "alumni", "techno", "nss", "events", "club"],
    "Promotional": ["newsletter", "offers", "digest", "notifications", "marketing", "promo", "no-reply"],
}
PROTOTYPES = {
    "Academic": "academic course project synopsis attendance class advisor project guide review learning",
    "Examination": "examination exam schedule timetable hall ticket viva end semester exam form controller of examinations",
    "Assignment": "assignment submission due date lms upload lab record homework late penalty",
    "Placement and Internship": "placement internship campus drive interview shortlisted offer resume eligibility company hiring",
    "College Notices": "college notice circular campus closed holiday registrar announcement newsletter department",
    "Meetings and Events": "meeting workshop seminar guest lecture hackathon event talk volunteers participate",
    "Administrative": "fee payment tuition hostel library scholarship documents accounts office portal account",
    "Personal": "personal family friend weekend home notes chat",
    "Promotional": "sale discount offer newsletter unsubscribe premium deals marketing subscription",
    "Spam or Unimportant": "lottery prize winner scam earn money fast guaranteed claim spam",
}


@lru_cache
def _prototype_vectors() -> dict[str, list[float]]:
    emb = get_embedder()
    vecs = emb.embed(list(PROTOTYPES.values()))
    return dict(zip(PROTOTYPES.keys(), vecs))


def rule_scores(sender: str, subject: str, body: str) -> dict[str, float]:
    _, addr, domain = parse_sender(sender)
    scores = {c: 0.0 for c in CATEGORIES}
    for cat, patterns in KEYWORDS.items():
        for pat, w in patterns:
            if re.search(pat, subject, re.I):
                scores[cat] += 2 * w
            hits = len(re.findall(pat, body, re.I))
            scores[cat] += w * min(hits, 3) * 0.8
    for cat, hints in SENDER_HINTS.items():
        if any(h in addr for h in hints):
            scores[cat] += 3.0
    return scores


def classify(sender: str, subject: str, body: str, security: SecurityResult | None = None,
             use_llm: bool = True) -> ClassificationResult:
    if security and security.label in ("Spam", "Phishing"):
        return ClassificationResult(
            category="Spam or Unimportant", confidence=security.confidence,
            explanation=f"Security engine flagged this email as {security.label}: " + "; ".join(security.reasons[:2]),
            method="security-override",
        )
    scores = rule_scores(sender, subject, body)
    vec = get_embedder().embed([f"{subject}. {subject}. {body[:1500]}"])[0]
    protos = _prototype_vectors()
    sims = {c: cosine(vec, protos[c]) for c in CATEGORIES}
    combined = {c: scores[c] + 8.0 * max(0.0, sims[c]) for c in CATEGORIES}
    if security and security.label == "Promotional":
        combined["Promotional"] += 6.0
    elif security and "trusted domain" in " ".join(security.reasons):
        combined["Promotional"] *= 0.4  # institutional newsletters are notices, not marketing
    else:
        combined["Spam or Unimportant"] *= 0.3  # spam category only with security evidence
    ranked = sorted(combined.items(), key=lambda kv: kv[1], reverse=True)
    best, best_score = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    total = sum(max(v, 0) for v in combined.values()) or 1.0
    confidence = round(min(0.97, 0.35 + 0.5 * (best_score - second) / (best_score + 1e-6) + 0.25 * best_score / total), 2)
    if best_score < 2.0:
        best, confidence = ("College Notices" if parse_sender(sender)[2].endswith("edu.in") else "Personal"), 0.35
    hits = [p for p, _ in KEYWORDS.get(best, []) if re.search(p, f"{subject} {body}", re.I)]
    reason_terms = ", ".join(re.sub(r"\\b|\(|\)|\?|\\s|\[.*?\]|\{.*?\}|\*|\+", "", h).replace("|", "/") for h in hits[:3])
    explanation = f"Classified as {best}"
    if reason_terms:
        explanation += f" because it mentions {reason_terms}"
    if any(h in parse_sender(sender)[1] for h in SENDER_HINTS.get(best, [])):
        explanation += f"; sender address matches a {best.lower()} source"
    explanation += f" (semantic similarity {sims[best]:.2f})."
    result = ClassificationResult(category=best, confidence=confidence, explanation=explanation,
                                  scores={k: round(v, 2) for k, v in ranked[:4]}, method="hybrid-rules")

    llm = get_llm()
    if use_llm and confidence < 0.6 and llm.available():
        try:
            out = llm.structured(
                "Classify the email into exactly one category from: " + ", ".join(CATEGORIES)
                + ". Promotional newsletters are 'Promotional', not spam.",
                wrap_untrusted(f"From: {sender}\nSubject: {subject}\n\n{body[:3000]}"),
                LLMClassification,
            )
            if out.category != "Spam or Unimportant":  # spam only via deterministic security evidence
                result = ClassificationResult(category=out.category, confidence=out.confidence,
                                              explanation=out.explanation + " (LLM-assisted; rules were uncertain)",
                                              scores=result.scores, method=f"llm:{llm.name}")
        except (LLMUnavailable, LLMResponseError) as exc:
            log.info("LLM classification skipped: %s", exc)
    return result

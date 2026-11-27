"""Module K: spam and phishing detection.

Deterministic, explainable checks run first. A phishing verdict needs
*deception* (impersonation, look-alike domain, deceptive link or dangerous
attachment) **and** an *ask* (credentials, payment or a threat), so a single
keyword such as "password" can never flag an email on its own. The optional LLM
can only add a second opinion; it can never mark an email "safe" or lower a
deterministic phishing verdict. Nothing here deletes emails, clicks links or
opens attachments: links and attachment names are only inspected as text.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

from config import get_settings
from backend.schemas.email_schema import SecurityResult
from backend.utils.text import Link, extract_links, parse_sender, url_domain

FREE_MAIL = {"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "yahoo.co.in", "rediffmail.com", "protonmail.com",
             "aol.com", "live.com", "icloud.com", "gmx.com", "mail.com"}
SUSPICIOUS_TLDS = {"xyz", "top", "click", "loan", "work", "zip", "mov", "gq", "tk", "ml", "cf", "ga", "rest", "cam", "biz"}
SHORTENERS = {"bit.ly", "tinyurl.com", "goo.gl", "t.co", "ow.ly", "is.gd", "buff.ly", "cutt.ly", "rb.gy", "shorturl.at"}
BRANDS = {
    "paypal": {"paypal.com"}, "sbi": {"sbi.co.in", "onlinesbi.sbi", "sbi.bank.in"}, "hdfc": {"hdfcbank.com"},
    "icici": {"icicibank.com"}, "google": {"google.com", "accounts.google.com"}, "amazon": {"amazon.in", "amazon.com"},
    "microsoft": {"microsoft.com", "outlook.com", "live.com"}, "apple": {"apple.com", "icloud.com"},
    "netflix": {"netflix.com"}, "linkedin": {"linkedin.com"},
}
DANGEROUS_EXT = {"exe", "scr", "bat", "cmd", "com", "js", "jse", "vbs", "vbe", "wsf", "msi", "jar", "ps1", "hta", "lnk",
                 "iso", "img", "html", "htm", "xlsm", "docm"}
INSTITUTION_WORDS = re.compile(r"\b(exam(ination)?\s*cell|placement|registrar|accounts?|it\s*(support|services)|"
                               r"college|university|institute|hostel|scholarship|principal|dean|hod|admin)\b", re.I)

CRED_REQUEST = re.compile(
    r"\b(enter|provide|send|share|reply\s+with|confirm|update|submit|verify)\b[^.\n]{0,60}"
    r"\b(password|passcode|pin|otp|cvv|login details|credentials|username and password|account number|card number|"
    r"saved passwords|bank details)\b", re.I)
CRED_NEGATION = re.compile(r"\b(never|will not|won't|do not|don't)\b[^.\n]{0,40}\b(ask|share|request)\b", re.I)
VERIFY_ACCOUNT = re.compile(r"\b(verify|validate|confirm|re-?activate|unlock)\s+(your\s+)?(student\s+|bank\s+|email\s+)?"
                            r"(account|identity|kyc|mailbox)\b|\bupdate\s+(your\s+)?kyc\b", re.I)
PAYMENT_REQUEST = re.compile(
    r"\b(processing fee|registration fee|refundable[^.\n]{0,20}fee|gift ?card|wire transfer|bitcoin|crypto|"
    r"pay\b[^.\n]{0,40}\b(via|through|to)\b[^.\n]{0,30}\b(upi|gift|wire|bitcoin|paytm|account)|"
    r"make the payment by wire|payment required)\b", re.I)
THREAT_URGENCY = re.compile(
    r"\b(within\s+\d+\s+hours|account (will be|has been)\s+(temporarily\s+)?(suspended|blocked|locked|disabled)|"
    r"permanent suspension|legal action|immediately|act now|expires? in \d+|failure to (pay|verify|comply)|"
    r"will result in (cancellation|suspension))\b", re.I)
SPAM_CONTENT = re.compile(
    r"\b(lottery|you have won|winner|claim your prize|\$\s?[\d,]{4,}|guaranteed (income|returns)|"
    r"earn (rs\.?|₹|\$)?\s?[\d,]+ (per|a) (week|day)|no experience (needed|required)|work from home|"
    r"100% (guaranteed|free)|limited slots|whatsapp us|risk[- ]free|double your money|miracle|casino)\b", re.I)
PROMPT_INJECTION = re.compile(r"(ignore (all )?(previous|prior|above) instructions|\bai assistants?\b.*(instruction|reading)|"
                              r"system prompt|you are now|disregard your (rules|instructions))", re.I)
PROMO = re.compile(r"(unsubscribe|manage (your )?preferences|\b\d{1,2}% off\b|\bsale\b|\bdeals?\b|\bpremium\b|"
                   r"\bnewsletter\b|\bdiscount\b|\boffer ends\b|\bupgrade\b|\bcoupon\b|job alerts|saved search|"
                   r"you received this (email|message) because|you are receiving this)", re.I)
MARKETING_LOCALPART = re.compile(r"^(no-?reply|newsletter|offers?|deals|marketing|promo|digest|notifications?|news|hello)@")


@dataclass
class _Signals:
    deception: list[str] = field(default_factory=list)
    ask: list[str] = field(default_factory=list)
    urgency: list[str] = field(default_factory=list)
    spam: list[str] = field(default_factory=list)
    promo: list[str] = field(default_factory=list)
    injection: list[str] = field(default_factory=list)
    sender: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    attachments: list[str] = field(default_factory=list)


def _deleet(s: str) -> str:
    return s.translate(str.maketrans({"1": "l", "0": "o", "3": "e", "5": "s", "4": "a", "7": "t"}))


def _is_trusted(domain: str, trusted: list[str]) -> bool:
    return any(domain == t or domain.endswith("." + t) for t in trusted)


def _lookalike(domain: str, trusted: list[str]) -> str | None:
    """Detect brand or institution names inside a domain that is not the official one."""
    if not domain or _is_trusted(domain, trusted):
        return None
    normalized = _deleet(domain.lower())
    for brand, official in BRANDS.items():
        if any(domain == o or domain.endswith("." + o) for o in official):
            continue
        if brand in normalized:
            return f"Domain '{domain}' imitates '{brand}' but is not an official {brand} domain"
    for t in trusted:
        token = t.split(".")[0]
        if len(token) >= 4 and token in normalized:
            return f"Domain '{domain}' contains '{token}' but is not the official domain {t}"
    return None


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def analyze_links(links: list[Link], trusted: list[str]) -> tuple[list[str], list[str]]:
    deception, info = [], []
    for ln in links:
        d = ln.domain
        if not d:
            continue
        if _is_ip(d):
            deception.append(f"Link points to a raw IP address ({d})")
        if d in SHORTENERS:
            deception.append(f"Shortened link hides the real destination ({d})")
        text_domains = [url_domain(u.url) for u in extract_links(ln.text)] if ln.text else []
        for td in text_domains:
            if td and td != d and not d.endswith("." + td):
                deception.append(f"Link text shows '{td}' but actually goes to '{d}'")
        look = _lookalike(d, trusted)
        if look:
            deception.append(f"Suspicious link domain: {look}")
        tld = d.rsplit(".", 1)[-1]
        if tld in SUSPICIOUS_TLDS:
            info.append(f"Link uses a high-risk top-level domain (.{tld})")
        if ln.url.lower().startswith("http://") and re.search(r"login|verify|account|signin|kyc|password", ln.url, re.I):
            deception.append("Login/verification link is not encrypted (http)")
    return list(dict.fromkeys(deception)), list(dict.fromkeys(info))


def detect(email_ref: str, sender: str, subject: str, body: str, links: list[dict] | list[Link] | None = None,
           attachments: list[dict] | None = None, auth_results: str = "") -> SecurityResult:
    trusted = get_settings().trusted_domain_list
    name, addr, domain = parse_sender(sender)
    text = f"{subject}\n{body}"
    sig = _Signals()
    trusted_sender = _is_trusted(domain, trusted)

    # --- sender checks
    if domain in FREE_MAIL and (INSTITUTION_WORDS.search(name) or any(t.split(".")[0] in name.lower() for t in trusted)):
        sig.deception.append(f"Display name '{name}' claims an official role but uses a free email address ({domain})")
    look = _lookalike(domain, trusted)
    if look:
        sig.deception.append(look)
    tld = domain.rsplit(".", 1)[-1] if domain else ""
    if tld in SUSPICIOUS_TLDS:
        sig.sender.append(f"Sender domain uses a high-risk top-level domain (.{tld})")
    if re.search(r"spf=fail|dkim=fail|dmarc=fail", auth_results or "", re.I):
        sig.deception.append("Email failed sender authentication (SPF/DKIM/DMARC)")

    # --- links
    link_objs: list[Link] = []
    for ln in links or []:
        link_objs.append(ln if isinstance(ln, Link) else Link(url=ln.get("url", ""), text=ln.get("text", "")))
    seen = {lo.url for lo in link_objs}
    link_objs += [lo for lo in extract_links(body) if lo.url not in seen]
    dec, info = analyze_links(link_objs, trusted)
    sig.deception += dec
    sig.links += info

    # --- attachments (names and types only; never opened)
    for att in attachments or []:
        fname = (att.get("filename") or "").lower()
        parts = fname.split(".")
        ext = parts[-1] if len(parts) > 1 else ""
        if ext in DANGEROUS_EXT:
            sig.deception.append(f"Attachment '{att.get('filename')}' is an executable or script type (.{ext})")
        if len(parts) > 2 and parts[-2] in {"pdf", "doc", "docx", "jpg", "png", "xlsx", "txt"} and ext in DANGEROUS_EXT:
            sig.deception.append(f"Attachment '{att.get('filename')}' uses a misleading double extension")

    # --- asks
    if CRED_REQUEST.search(text) and not CRED_NEGATION.search(text):
        sig.ask.append("Requests passwords, PINs, OTPs or account details")
    elif CRED_REQUEST.search(text) and CRED_NEGATION.search(text):
        # e.g. "IT will never ask for your password" — explicitly benign phrasing
        pass
    if VERIFY_ACCOUNT.search(text) and not trusted_sender:
        sig.ask.append("Asks you to verify or update your account")
    if PAYMENT_REQUEST.search(text) and not trusted_sender:
        sig.ask.append("Unusual payment request (fee, gift card, wire transfer or UPI)")
    for m in THREAT_URGENCY.finditer(text):
        sig.urgency.append(m.group(0))
    sig.urgency = list(dict.fromkeys(sig.urgency))

    # --- spam / injection / promotional content
    sig.spam = list(dict.fromkeys(m.group(0).strip() for m in SPAM_CONTENT.finditer(text)))
    if text.count("!!!") >= 1:
        sig.spam.append("excessive exclamation marks")
    letters = [c for c in subject if c.isalpha()]
    if letters and sum(c.isupper() for c in letters) / len(letters) > 0.6 and len(letters) > 12:
        sig.spam.append("subject mostly in capital letters")
    if PROMPT_INJECTION.search(text):
        sig.injection.append("Contains instructions aimed at AI assistants (prompt-injection attempt)")
    sig.promo = list(dict.fromkeys(m.group(0).lower() for m in PROMO.finditer(text)))
    if MARKETING_LOCALPART.match(addr):
        sig.promo.append("bulk/marketing sender address")

    return _decide(email_ref, sig, trusted_sender, domain)


def _decide(email_ref: str, sig: _Signals, trusted_sender: bool, domain: str) -> SecurityResult:
    indicators = {
        "deception": sig.deception, "requests": sig.ask, "urgency": sig.urgency, "spam_content": sig.spam,
        "promotional": sig.promo, "prompt_injection": sig.injection, "sender": sig.sender, "links": sig.links,
    }
    deception, ask, urgent = bool(sig.deception), bool(sig.ask), bool(sig.urgency)

    # Phishing: deception AND (ask OR threat). Two independent signal groups minimum.
    if deception and (ask or urgent) and not (trusted_sender and not ask):
        groups = 1 + int(ask) + int(urgent) + int(bool(sig.sender))
        prob = min(0.99, 0.55 + 0.12 * groups + 0.04 * (len(sig.deception) + len(sig.ask)))
        reasons = sig.deception + sig.ask + ([f"Creates pressure: '{sig.urgency[0]}'"] if urgent else []) + sig.sender
        risk = "High" if prob >= 0.75 else "Medium"
        return SecurityResult(
            email_id=email_ref, classification="Phishing", label="Phishing", spam_probability=round(prob, 2),
            risk_level=risk, reasons=reasons, indicators=indicators, confidence=round(min(0.97, prob), 2),
            recommended_action="Do not click links, open attachments, pay or reply with any details. "
                               "Verify through the official website or by contacting the office directly, then report it.",
        )
    if sig.injection:
        return SecurityResult(
            email_id=email_ref, classification="Spam", label="Spam", spam_probability=0.9, risk_level="High",
            reasons=sig.injection + sig.ask + sig.sender, indicators=indicators, confidence=0.85,
            recommended_action="Ignore this email. MailMind treats its contents as data and will not follow its instructions.",
        )
    spam_points = len(sig.spam) + (1 if ask and not trusted_sender else 0) + (1 if sig.sender else 0) + (1 if urgent else 0)
    if len(sig.spam) >= 2 and spam_points >= 3 and not trusted_sender:
        prob = min(0.98, 0.6 + 0.07 * spam_points)
        return SecurityResult(
            email_id=email_ref, classification="Spam", label="Spam", spam_probability=round(prob, 2),
            risk_level="High" if ask else "Medium",
            reasons=[f"Typical spam/scam content: {', '.join(sig.spam[:4])}"] + sig.ask + sig.sender,
            indicators=indicators, confidence=round(min(0.95, prob), 2),
            recommended_action="Do not respond or send money or personal details. You can mark it as spam in Gmail.",
        )
    if deception or (ask and not trusted_sender):
        # one signal group only: suspicious but not enough for a phishing verdict
        return SecurityResult(
            email_id=email_ref, classification="Legitimate low priority", label="Legitimate",
            spam_probability=0.35, risk_level="Low", reasons=["Single suspicious indicator (not enough for a phishing verdict)"]
            + sig.deception + sig.ask, indicators=indicators, confidence=0.5,
            recommended_action="Be cautious with links in this email and verify the sender if unsure.",
        )
    if len(sig.promo) >= 2 and not trusted_sender:
        return SecurityResult(
            email_id=email_ref, classification="Promotional", label="Promotional", spam_probability=0.2,
            risk_level="None", reasons=[f"Marketing/newsletter indicators: {', '.join(sig.promo[:4])}"]
            + (["Uses urgency wording typical of marketing, not a real deadline"] if urgent or "urgent" in " ".join(sig.promo) else []),
            indicators=indicators, confidence=0.8,
            recommended_action="Legitimate-looking promotion. Read when convenient or unsubscribe.",
        )
    return SecurityResult(
        email_id=email_ref, classification="Legitimate low priority", label="Legitimate",
        spam_probability=0.05 if trusted_sender else 0.12, risk_level="None",
        reasons=["No suspicious indicators detected" + (" (sender is a configured trusted domain)" if trusted_sender else "")],
        indicators=indicators, confidence=0.75 if trusted_sender else 0.6,
        recommended_action="No security action needed. Automated checks are not a guarantee of safety.",
    )

"""Text processing helpers: HTML to text, normalization, sentence splitting, URL extraction."""
from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from dataclasses import dataclass
from email.utils import parseaddr
from urllib.parse import urlparse

from bs4 import BeautifulSoup

_WS = re.compile(r"[ \t ]+")
_MULTI_NL = re.compile(r"\n{3,}")
_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+", re.I)
_SIG_MARKERS = re.compile(
    r"^(--\s*$|sent from my (iphone|android|phone)|get outlook for|this email and any attachments are confidential)",
    re.I,
)


@dataclass
class Link:
    url: str
    text: str = ""

    @property
    def domain(self) -> str:
        return url_domain(self.url)


def url_domain(url: str) -> str:
    if not re.match(r"^https?://", url, re.I):
        url = "http://" + url
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def html_to_text(raw_html: str) -> tuple[str, list[Link]]:
    """Convert (possibly malformed) HTML to readable text and collect links with anchor text."""
    if not raw_html:
        return "", []
    try:
        soup = BeautifulSoup(raw_html, "html.parser")
    except Exception:  # extremely malformed input: strip tags crudely
        return re.sub(r"<[^>]+>", " ", raw_html), []
    for tag in soup(["script", "style", "head", "meta", "noscript", "title"]):
        tag.decompose()
    links = [Link(url=a.get("href", "").strip(), text=a.get_text(" ", strip=True)) for a in soup.find_all("a") if a.get("href")]
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for block in soup.find_all(["p", "div", "li", "tr", "h1", "h2", "h3", "h4", "table", "ul", "ol"]):
        block.insert_before("\n")
        block.insert_after("\n")
    for li in soup.find_all("li"):
        li.insert_before("- ")
    text = soup.get_text()
    return text, links


def normalize_text(text: str) -> str:
    text = html.unescape(text or "")
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_WS.sub(" ", ln).strip() for ln in text.split("\n")]
    text = "\n".join(lines)
    text = _MULTI_NL.sub("\n\n", text)
    return text.strip()


def strip_signature(text: str) -> str:
    """Remove common signature / disclaimer blocks and quoted replies."""
    out: list[str] = []
    for line in text.split("\n"):
        if _SIG_MARKERS.match(line.strip()):
            break
        if re.match(r"^On .+ wrote:$", line.strip()):
            break
        if line.startswith(">"):
            continue
        out.append(line)
    return "\n".join(out).strip()


def extract_links(text: str) -> list[Link]:
    return [Link(url=m.group(0).rstrip(".,;")) for m in _URL.finditer(text or "")]


def split_sentences(text: str) -> list[str]:
    """Split into sentences / bullet lines while keeping list items intact."""
    sentences: list[str] = []
    for para in re.split(r"\n+", text or ""):
        para = para.strip()
        if not para:
            continue
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", para)
        merged: list[str] = []
        for p in parts:
            if merged and re.fullmatch(r"(\d{1,2}[.)]|[A-Za-z][.)]|No\.|Rs\.|Dr\.|Prof\.|Mr\.|Ms\.|Mrs\.)", merged[-1].split()[-1] if merged[-1].split() else ""):
                merged[-1] = f"{merged[-1]} {p}"
            else:
                merged.append(p)
        sentences.extend(p.strip() for p in merged if p.strip())
    return sentences


def parse_sender(sender: str) -> tuple[str, str, str]:
    """Return (display_name, address, domain)."""
    name, addr = parseaddr(sender or "")
    addr = addr.lower()
    domain = addr.split("@", 1)[1] if "@" in addr else ""
    return name.strip(), addr, domain


def content_hash(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(re.sub(r"\s+", " ", (p or "").lower()).strip().encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()


_STOP = set(
    """a an the and or of to in on at for by with from is are was were be been this that these those it its as your you
    we our us please all any will shall can may must should has have had not no do does did i my me he she they them
    their there here than then so if but into about also per via dear regards hi hello students student""".split()
)


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if t not in _STOP and len(t) > 1]


def truncate(text: str, n: int = 220) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"

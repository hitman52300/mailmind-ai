"""Deterministic date/time expression finder and normalizer.

Handles absolute dates ("30 November 2026", "December 5", "2026-12-05", "04/12"),
relative dates ("tomorrow", "next Monday", "within three days") resolved against
the email timestamp in the configured timezone, times ("5:00 PM", "17:00",
"noon") and vague expressions ("next week", "first week of December") that must
be verified by the user. It never guesses a date that is not in the text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
     "december"], start=1)}
MONTH_ABBR = {k[:3]: v for k, v in MONTHS.items()}
MONTH_ABBR["sept"] = 9
WEEKDAYS = {d: i for i, d in enumerate(["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])}
NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "fourteen": 14, "fifteen": 15, "a": 1}

_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_WD = r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|wed|thu|fri|sat|sun)"

RE_RANGE_DMY = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:to|-|–|and)\s*(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON}\b\.?,?\s*(\d{{4}})?", re.I)
RE_DMY = re.compile(rf"\b(?:{_WD},?\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}\b\.?,?\s*(\d{{4}})?\b", re.I)
RE_MDY = re.compile(rf"\b(?:{_WD},?\s+)?{_MON}\b\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s*(\d{{4}}))?\b", re.I)
RE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
RE_NUM = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b|\b(\d{1,2})-(\d{1,2})-(\d{4})\b")
RE_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)(?![a-z])|\b([01]?\d|2[0-3]):([0-5]\d)\b(?!\s*(?:a\.?m|p\.?m))|\b(noon|midnight)\b", re.I)
RE_REL_DAY = re.compile(r"\b(day after tomorrow|tomorrow|today)(?:'s)?\b", re.I)
RE_NEXT_WD = re.compile(rf"\b(next|this|coming)\s+{_WD}\b", re.I)
RE_WITHIN = re.compile(r"\b(?:within|in)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|fourteen|fifteen|a)\s+(working\s+)?(day|days|week|weeks|hour|hours)\b", re.I)
RE_END_MONTH = re.compile(r"\b(?:by\s+)?(?:the\s+)?end of (?:this|the) month\b", re.I)
RE_VAGUE = re.compile(rf"\b(next week|this week|later this month|(?:first|second|third|last) week of {_MON}|early {_MON}|mid[- ]{_MON}|end of the week|(?:date|time|venue)[^.]{{0,20}}(?:to be announced|will be (?:announced|shared))|tba|tbd)\b", re.I)


@dataclass
class DateMention:
    start: int
    end: int
    text: str
    value: Optional[datetime]
    has_time: bool = False
    relative: bool = False
    ambiguous: bool = False
    vague: bool = False
    notes: list[str] = field(default_factory=list)


def _month(tok: str) -> int:
    tok = tok.lower().rstrip(".")
    return MONTHS.get(tok) or MONTH_ABBR.get(tok[:4] if tok.startswith("sept") else tok[:3], 0)


def _infer_year(month: int, day: int, ref: datetime) -> int:
    """Pick the year that puts the date closest to (and preferably after) the email date."""
    for y in (ref.year, ref.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if d >= ref.date() - timedelta(days=60):
            return y
    return ref.year + 1


def _safe_date(y: int, m: int, d: int) -> Optional[date]:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def find_times(text: str) -> list[tuple[int, int, time]]:
    out = []
    for m in RE_TIME.finditer(text):
        if m.group(6):
            t = time(12, 0) if m.group(6).lower() == "noon" else time(23, 59)
        elif m.group(3):
            h = int(m.group(1)) % 12
            if m.group(3).lower().startswith("p"):
                h += 12
            mi = int(m.group(2) or 0)
            if h > 23 or mi > 59:
                continue
            t = time(h, mi)
        else:
            t = time(int(m.group(4)), int(m.group(5)))
        out.append((m.start(), m.end(), t))
    return out


def find_dates(text: str, ref: datetime, tzinfo: ZoneInfo) -> list[DateMention]:
    """Find date expressions in ``text``; ``ref`` is the email timestamp (aware)."""
    ref = ref.astimezone(tzinfo)
    found: list[DateMention] = []
    taken: list[tuple[int, int]] = []

    def free(a: int, b: int) -> bool:
        return all(b <= x or a >= y for x, y in taken)

    def add(m: re.Match, d: Optional[date], **kw) -> None:
        if not free(m.start(), m.end()):
            return
        taken.append((m.start(), m.end()))
        value = datetime.combine(d, time(0, 0), tzinfo) if d else None
        found.append(DateMention(m.start(), m.end(), m.group(0), value, **kw))

    for m in RE_RANGE_DMY.finditer(text):
        mon = _month(m.group(3))
        y = int(m.group(4)) if m.group(4) else _infer_year(mon, int(m.group(1)), ref)
        add(m, _safe_date(y, mon, int(m.group(1))), notes=[f"date range; using start date ({m.group(0)})"])
    for m in RE_ISO.finditer(text):
        add(m, _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in RE_DMY.finditer(text):
        mon, day = _month(m.group(3)), int(m.group(2))
        y = int(m.group(4)) if m.group(4) else _infer_year(mon, day, ref)
        d = _safe_date(y, mon, day)
        notes, amb = [], False
        if m.group(1) and d and WEEKDAYS.get(_full_wd(m.group(1))) != d.weekday():
            amb = True
            notes.append(f"weekday '{m.group(1)}' does not match {d.isoformat()}")
        add(m, d, ambiguous=amb, notes=notes)
    for m in RE_MDY.finditer(text):
        mon, day = _month(m.group(2)), int(m.group(3))
        y = int(m.group(4)) if m.group(4) else _infer_year(mon, day, ref)
        add(m, _safe_date(y, mon, day))
    for m in RE_NUM.finditer(text):
        g = m.groups()
        a, b, y = (int(g[0]), int(g[1]), g[2]) if g[0] else (int(g[3]), int(g[4]), g[5])
        if not (1 <= a <= 31 and 1 <= b <= 12):
            continue
        if re.search(r"\d\s*$", text[max(0, m.start() - 2):m.start()]) or re.match(r"\s*%", text[m.end():m.end() + 2]):
            continue
        year = (int(y) + 2000 if len(y) == 2 else int(y)) if y else _infer_year(b, a, ref)
        d = _safe_date(year, b, a)  # Indian convention: DD/MM
        amb = a <= 12 and a != b
        add(m, d, ambiguous=amb, notes=[f"numeric date '{m.group(0)}' read as DD/MM; could also be MM/DD"] if amb else [])
    for m in RE_REL_DAY.finditer(text):
        word = m.group(1).lower()
        offset = {"today": 0, "tomorrow": 1, "day after tomorrow": 2}[word]
        add(m, ref.date() + timedelta(days=offset), relative=True, notes=[f"'{word}' resolved from email date {ref.date()}"])
    for m in RE_NEXT_WD.finditer(text):
        target = WEEKDAYS[_full_wd(m.group(2))]
        cur = ref.weekday()
        if m.group(1).lower() == "next":
            monday_next_week = ref.date() + timedelta(days=7 - cur)
            d = monday_next_week + timedelta(days=target)
        else:
            delta = (target - cur) % 7
            d = ref.date() + timedelta(days=delta or 7)
        add(m, d, relative=True, notes=[f"'{m.group(0)}' resolved from email date {ref.date()} ({ref.strftime('%A')})"])
    for m in RE_WITHIN.finditer(text):
        n = int(m.group(1)) if m.group(1).isdigit() else NUM_WORDS[m.group(1).lower()]
        unit = m.group(3).lower()
        if unit.startswith("hour"):
            dt = ref + timedelta(hours=n)
            if not free(m.start(), m.end()):
                continue
            taken.append((m.start(), m.end()))
            found.append(DateMention(m.start(), m.end(), m.group(0), dt, has_time=True, relative=True,
                                     notes=[f"'{m.group(0)}' counted from email time"]))
            continue
        days = n * 7 if unit.startswith("week") else n
        add(m, ref.date() + timedelta(days=days), relative=True,
            notes=[f"'{m.group(0)}' counted from email date {ref.date()}"] + (["working days approximated as calendar days"] if m.group(2) else []),
            ambiguous=bool(m.group(2)))
    for m in RE_END_MONTH.finditer(text):
        nxt = (ref.replace(day=28) + timedelta(days=4)).date()
        add(m, nxt - timedelta(days=nxt.day), relative=True, ambiguous=True, notes=["'end of the month' interpreted as the last day"])
    for m in RE_VAGUE.finditer(text):
        if free(m.start(), m.end()):
            taken.append((m.start(), m.end()))
            found.append(DateMention(m.start(), m.end(), m.group(0), None, vague=True,
                                     notes=[f"vague timeframe '{m.group(0)}' - exact date not given"]))
    found.sort(key=lambda x: x.start)
    return found


def _full_wd(tok: str) -> str:
    tok = tok.lower()
    for full in WEEKDAYS:
        if full.startswith(tok[:3]):
            return full
    return tok


def attach_time(text: str, mention: DateMention, tzinfo: ZoneInfo, times: list[tuple[int, int, time]] | None = None,
                taken_dates: list[DateMention] | None = None) -> DateMention:
    """Attach the nearest time expression that follows the date (or directly precedes it)."""
    if mention.value is None or mention.has_time:
        return mention
    times = times if times is not None else find_times(text)
    others = [d.start for d in (taken_dates or []) if d.start > mention.end]
    limit = min(others) if others else len(text)
    best = None
    for s, e, t in times:
        if mention.end <= s <= min(limit, mention.end + 45):
            best = t
            break
    if best is None:
        for s, e, t in reversed(times):
            if mention.start - 25 <= e <= mention.start:
                best = t
                break
    if best is not None:
        mention.value = datetime.combine(mention.value.date(), best, tzinfo)
        mention.has_time = True
    return mention

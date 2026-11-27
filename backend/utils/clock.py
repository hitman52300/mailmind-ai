"""Time helpers.

Demo Mode uses a fixed clock (stored in the demo dataset) so that relative
dates ("tomorrow"), "upcoming" lists and the evaluation are reproducible.
Live Mode uses the real current time. All datetimes are timezone-aware.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

from config import get_settings

_override: datetime | None = None


def tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


@lru_cache
def _dataset_now(path: str) -> datetime | None:
    try:
        with open(path, encoding="utf-8") as fh:
            value = json.load(fh).get("demo_now")
        return datetime.fromisoformat(value) if value else None
    except (OSError, ValueError):
        return None


def set_now(value: datetime | None) -> None:
    """Override the clock (used by tests and the evaluation)."""
    global _override
    _override = value


def now() -> datetime:
    s = get_settings()
    if _override is not None:
        return _override.astimezone(tz())
    if s.is_demo:
        if s.demo_now:
            return datetime.fromisoformat(s.demo_now).astimezone(tz())
        ds = _dataset_now(str(s.demo_dataset))
        if ds:
            return ds.astimezone(tz())
    return datetime.now(timezone.utc).astimezone(tz())


def to_local(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:  # SQLite returns naive datetimes; we always store UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz())


def to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz())
    return dt.astimezone(timezone.utc)


def humanize_delta(target: datetime | None, ref: datetime | None = None) -> str:
    if target is None:
        return "no date"
    ref = ref or now()
    target = to_local(target)
    days = (target.date() - ref.date()).days
    if target < ref:
        hours = (ref - target).total_seconds() / 3600
        return "overdue" if hours > 1 else "just passed"
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return f"in {days} days"


def fmt(dt: datetime | None, with_time: bool = True) -> str:
    if dt is None:
        return "No date"
    dt = to_local(dt)
    return dt.strftime("%a, %d %b %Y %I:%M %p") if with_time else dt.strftime("%a, %d %b %Y")

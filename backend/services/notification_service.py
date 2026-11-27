"""Background scheduling (APScheduler): periodic inbox sync and scheduled briefings.

Disabled by default (set MAILMIND_ENABLE_SCHEDULER=true to enable). Briefings
are stored in the database and shown in the dashboard; MailMind never emails or
messages the user on its own. Each user's briefing frequency preference
(daily / twice / weekly / off) is respected.
"""
from __future__ import annotations

from config import get_settings
from backend.utils.logging_config import get_logger

log = get_logger("scheduler")
_scheduler = None


def _user_ids() -> list[int]:
    from sqlalchemy import select

    from backend.database.connection import session_scope
    from backend.database.models import User

    with session_scope() as s:
        return list(s.scalars(select(User.id)))


def sync_all_users() -> None:
    from backend.services.app_service import MailMindService

    for uid in _user_ids():
        try:
            MailMindService(uid).synchronize_inbox()
        except Exception as exc:
            log.error("Scheduled sync failed for user %s: %s", uid, type(exc).__name__)


def briefing_all_users(kind: str) -> None:
    from backend.services.app_service import MailMindService

    for uid in _user_ids():
        svc = MailMindService(uid)
        freq = svc.get_settings_view()["preferences"]["briefing_frequency"]
        if freq == "off" or (kind == "evening" and freq != "twice") or (kind == "weekly" and freq not in ("weekly", "daily", "twice")):
            continue
        try:
            svc.briefing(kind)
        except Exception as exc:
            log.error("Scheduled %s briefing failed for user %s: %s", kind, uid, type(exc).__name__)


def start_scheduler() -> bool:
    global _scheduler
    s = get_settings()
    if not s.enable_scheduler or _scheduler is not None:
        return False
    from apscheduler.schedulers.background import BackgroundScheduler

    _scheduler = BackgroundScheduler(timezone=s.timezone)
    _scheduler.add_job(sync_all_users, "interval", minutes=s.sync_interval_minutes, id="sync", max_instances=1, coalesce=True)
    _scheduler.add_job(briefing_all_users, "cron", hour=s.briefing_hour, args=["morning"], id="morning")
    _scheduler.add_job(briefing_all_users, "cron", hour=18, args=["evening"], id="evening")
    _scheduler.add_job(briefing_all_users, "cron", day_of_week="sun", hour=19, args=["weekly"], id="weekly")
    _scheduler.start()
    log.info("Scheduler started (sync every %s min, briefing at %s:00)", s.sync_interval_minutes, s.briefing_hour)
    return True


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None

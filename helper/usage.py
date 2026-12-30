"""Counts the bytes actually transferred (including retries and cancelled files).

Kept in memory while a file is transferring, then added to the database per day."""
import logging
from datetime import date, datetime, timedelta, timezone

import config
from database.setting_info import db

log = logging.getLogger(__name__)
_pending: dict[tuple[int, str], list[int]] = {}  # (user_id, day) -> [down, up]


def today() -> date:
    return datetime.now(timezone(timedelta(hours=config.UTC_OFFSET))).date()


def add(user_id: int, down: int = 0, up: int = 0) -> None:
    entry = _pending.setdefault((user_id, today().isoformat()), [0, 0])
    entry[0] += down
    entry[1] += up


async def flush() -> None:
    for key in list(_pending):
        down, up = _pending.pop(key, (0, 0))
        if not down and not up:
            continue
        try:
            await db.add_usage(key[0], key[1], down, up)
        except Exception as e:  # keep it for the next try
            log.warning("could not save data usage: %s", e)
            entry = _pending.setdefault(key, [0, 0])
            entry[0] += down
            entry[1] += up


def summarize(rows: list[dict], now: date) -> list[tuple[str, int, int]]:
    """[(period, downloaded, uploaded)]"""
    month = now.replace(day=1)
    last_month_end = month - timedelta(days=1)
    periods = (
        ("Today", now, now),
        ("Yesterday", now - timedelta(days=1), now - timedelta(days=1)),
        ("Last 7 Days", now - timedelta(days=6), now),
        ("This Month", month, now),
        ("Last Month", last_month_end.replace(day=1), last_month_end),
        ("Total", date.min, date.max),
    )
    result = []
    for label, start, end in periods:
        picked = [r for r in rows if start <= date.fromisoformat(r["day"]) <= end]
        result.append((label, sum(r.get("down", 0) for r in picked), sum(r.get("up", 0) for r in picked)))
    return result

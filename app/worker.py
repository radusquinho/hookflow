"""Runs queued actions. Failures retry with exponential backoff (30 s, 60 s, 120 s...) and stop after max_attempts."""

from datetime import datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .actions import REGISTRY
from .db import ActionRun, utcnow

BASE_DELAY = timedelta(seconds=30)


def process_due(
    sessions: sessionmaker, http: httpx.Client, max_attempts: int, now: datetime | None = None
) -> dict[str, int]:
    now = now or utcnow()
    counts = {"done": 0, "retry": 0, "failed": 0}
    with sessions() as session:
        due = session.scalars(
            select(ActionRun)
            .where(ActionRun.state == "pending", ActionRun.next_attempt_at <= now)
            .order_by(ActionRun.id)
            .limit(50)
        ).all()
        for run in due:
            outcome = _run_one(session, run, http, max_attempts, now)
            counts[outcome] += 1
            session.commit()
    return counts


def _run_one(session: Session, run: ActionRun, http: httpx.Client, max_attempts: int, now: datetime) -> str:
    run.attempts += 1
    try:
        with session.begin_nested():  # a failed action rolls back only its own changes
            run.result = REGISTRY[run.action](run.params, run.event, session, http)[:500]
        run.state = "done"
        return "done"
    except Exception as exc:  # any failure is retried; the message is kept for the log
        run.result = f"{type(exc).__name__}: {exc}"[:500]
        if run.attempts >= max_attempts:
            run.state = "failed"
            return "failed"
        run.next_attempt_at = now + BASE_DELAY * (2 ** (run.attempts - 1))
        return "retry"

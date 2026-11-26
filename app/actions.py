"""What a rule can do. Each action gets its parameters, the event and a database session,
returns a short result for the log, and raises to ask the worker for a retry."""

import os
from typing import Any

import httpx
from sqlalchemy.orm import Session

from .db import Event, Task
from .rules import render


def create_task(params: dict[str, Any], event: Event, session: Session, http: httpx.Client) -> str:
    title = render(params.get("title", "Follow up on {event}"), {"event": event.event_type, **event.payload})
    task = Task(event_id=event.id, title=title[:200], assignee=params.get("assignee", "unassigned"))
    session.add(task)
    session.flush()
    return f"task #{task.id} for {task.assignee}"


def notify(params: dict[str, Any], event: Event, session: Session, http: httpx.Client) -> str:
    """POST a short JSON message (Slack/Teams-style incoming webhook). No URL configured = dry run."""
    url = os.path.expandvars(params.get("url", "")).strip()
    text = render(params.get("text", "{event}"), {"event": event.event_type, **event.payload})
    if not url or url.startswith("$"):
        return f"dry run (no url): {text}"[:500]
    response = http.post(url, json={"text": text, "source": event.source, "event": event.event_type})
    response.raise_for_status()
    return f"sent to {httpx.URL(url).host}: HTTP {response.status_code}"


def report(params: dict[str, Any], event: Event, session: Session, http: httpx.Client) -> str:
    """Marks the event for the daily CSV report (see reports.py)."""
    return f"included in report '{params.get('name', 'daily')}'"


REGISTRY = {"create_task": create_task, "notify": notify, "report": report}

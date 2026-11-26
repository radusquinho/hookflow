"""Hookflow: receives signed webhooks, matches them against YAML rules and queues actions for the worker."""

import asyncio
import io
import json
from contextlib import asynccontextmanager, suppress
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from . import worker
from .config import Settings, load_settings
from .db import ActionRun, Event, Task, make_session_factory
from .reports import daily_summary
from .rules import load_rules, matching
from .security import verify


class AcceptedEvent(BaseModel):
    event_id: int
    duplicate: bool
    matched_rules: list[str]
    queued_actions: int


class RunView(BaseModel):
    id: int
    rule: str
    action: str
    state: str
    attempts: int
    result: str | None


class EventView(BaseModel):
    id: int
    source: str
    event_type: str
    idempotency_key: str
    received_at: str
    payload: dict[str, Any]
    runs: list[RunView]


class TaskView(BaseModel):
    id: int
    event_id: int
    title: str
    assignee: str
    done: bool


def create_app(settings: Settings | None = None, http: httpx.Client | None = None, run_worker: bool = True) -> FastAPI:
    settings = settings or load_settings()
    sessions = make_session_factory(settings.database_url)
    rules = load_rules(settings.rules_file)
    client = http or httpx.Client(timeout=10)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        task = None
        if run_worker:

            async def loop():
                while True:
                    await run_in_threadpool(worker.process_due, sessions, client, settings.max_attempts)
                    await asyncio.sleep(settings.worker_interval_seconds)

            task = asyncio.create_task(loop())
        yield
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(
        title="Hookflow",
        version="1.0.0",
        lifespan=lifespan,
        description="Signed webhooks in, rule-based automations out.",
    )
    app.state.sessions = sessions
    app.state.http = client
    app.state.settings = settings

    def db():
        with sessions() as session:
            yield session

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "rules": [r.name for r in rules]}

    @app.post("/hooks/{source}", status_code=202, response_model=AcceptedEvent)
    async def receive(
        source: str,
        request: Request,
        response: Response,
        x_signature: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None),
        x_event_type: str | None = Header(default=None),
        session: Session = Depends(db),
    ) -> AcceptedEvent:
        body = await request.body()
        if not verify(body, settings.signing_secret, x_signature):
            raise HTTPException(401, "Invalid or missing X-Signature")
        if not idempotency_key:
            raise HTTPException(400, "Idempotency-Key header is required")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            raise HTTPException(400, "Body must be JSON") from None
        if not isinstance(payload, dict):
            raise HTTPException(400, "Body must be a JSON object")
        event_type = x_event_type or str(payload.get("event", "unknown"))

        existing = session.scalar(select(Event).where(Event.source == source, Event.idempotency_key == idempotency_key))
        if existing:
            response.status_code = 200
            return AcceptedEvent(event_id=existing.id, duplicate=True, matched_rules=[], queued_actions=0)

        event = Event(source=source, idempotency_key=idempotency_key, event_type=event_type, payload=payload)
        session.add(event)
        matched = matching(rules, source, event_type, payload)
        queued = 0
        try:
            session.flush()
            for rule in matched:
                for action in rule.actions:
                    session.add(ActionRun(event_id=event.id, rule=rule.name, action=action.name, params=action.params))
                    queued += 1
            session.commit()
        except IntegrityError:  # two copies arrived at the same moment: the other one won
            session.rollback()
            existing = session.scalar(
                select(Event).where(Event.source == source, Event.idempotency_key == idempotency_key)
            )
            response.status_code = 200
            return AcceptedEvent(event_id=existing.id, duplicate=True, matched_rules=[], queued_actions=0)
        return AcceptedEvent(
            event_id=event.id, duplicate=False, matched_rules=[r.name for r in matched], queued_actions=queued
        )

    @app.get("/events", response_model=list[EventView])
    def events(limit: int = 50, session: Session = Depends(db)) -> list[EventView]:
        rows = session.scalars(
            select(Event).options(selectinload(Event.runs)).order_by(Event.id.desc()).limit(min(limit, 200))
        )
        return [_event_view(e) for e in rows]

    @app.get("/events/{event_id}", response_model=EventView)
    def event(event_id: int, session: Session = Depends(db)) -> EventView:
        found = session.get(Event, event_id)
        if not found:
            raise HTTPException(404, f"Event {event_id} not found")
        return _event_view(found)

    @app.get("/tasks", response_model=list[TaskView])
    def tasks(open_only: bool = True, session: Session = Depends(db)) -> list[TaskView]:
        query = select(Task).order_by(Task.id)
        if open_only:
            query = query.where(Task.done.is_(False))
        return [TaskView.model_validate(t, from_attributes=True) for t in session.scalars(query)]

    @app.post("/tasks/{task_id}/done", response_model=TaskView)
    def complete(task_id: int, session: Session = Depends(db)) -> TaskView:
        task = session.get(Task, task_id)
        if not task:
            raise HTTPException(404, f"Task {task_id} not found")
        task.done = True
        session.commit()
        return TaskView.model_validate(task, from_attributes=True)

    @app.post("/worker/run")
    def run_now() -> dict[str, int]:
        """Process due actions immediately instead of waiting for the background loop."""
        return worker.process_due(sessions, client, settings.max_attempts)

    @app.get("/reports/daily.csv")
    def report(session: Session = Depends(db)) -> Response:
        buffer = io.StringIO()
        daily_summary(session).to_csv(buffer, index=False)
        return Response(
            buffer.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=hookflow-daily.csv"},
        )

    return app


def _event_view(e: Event) -> EventView:
    return EventView(
        id=e.id,
        source=e.source,
        event_type=e.event_type,
        idempotency_key=e.idempotency_key,
        received_at=e.received_at.isoformat() + "Z",
        payload=e.payload,
        runs=[RunView.model_validate(r, from_attributes=True) for r in e.runs],
    )

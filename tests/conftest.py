import json
import os
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.config import Settings
from app.db import Base
from app.main import create_app
from app.security import sign

SECRET = "test-secret"
RULES = Path(__file__).parent.parent / "rules.yml"


class FakeNotifyServer:
    """Stands in for Slack/Teams. Set .status to make it fail."""

    def __init__(self) -> None:
        self.status = 200
        self.calls: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(json.loads(request.content))
        return httpx.Response(self.status)


@pytest.fixture
def notify_server() -> FakeNotifyServer:
    return FakeNotifyServer()


@pytest.fixture
def database_url(tmp_path) -> str:
    """SQLite file per test by default; CI also runs the suite on PostgreSQL via HOOKFLOW_TEST_DATABASE_URL."""
    url = os.getenv("HOOKFLOW_TEST_DATABASE_URL")
    if not url:
        return f"sqlite:///{tmp_path / 'test.db'}"
    engine = create_engine(url)
    Base.metadata.drop_all(engine)  # start every test from empty tables
    engine.dispose()
    return url


@pytest.fixture
def client(database_url, notify_server, monkeypatch) -> TestClient:
    monkeypatch.setenv("HOOKFLOW_NOTIFY_URL", "https://hooks.example.test/notify")
    settings = Settings(
        database_url=database_url,
        signing_secret=SECRET,
        rules_file=RULES,
        worker_interval_seconds=3600,
        max_attempts=3,
    )
    http = httpx.Client(transport=httpx.MockTransport(notify_server.handler))
    app = create_app(settings, http=http, run_worker=False)
    with TestClient(app) as test_client:
        yield test_client


def post_event(client: TestClient, payload: dict, key: str, source: str = "request-desk", secret: str = SECRET):
    body = json.dumps(payload).encode()
    return client.post(
        f"/hooks/{source}",
        content=body,
        headers={"X-Signature": sign(body, secret), "Idempotency-Key": key, "Content-Type": "application/json"},
    )

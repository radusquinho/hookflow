from datetime import timedelta

from app import worker
from app.db import utcnow
from tests.conftest import post_event

ESCALATION = {"event": "SLA_ESCALATED", "requestId": 12, "type": "EXPENSE", "requester": "ana", "status": "ESCALATED"}


def test_unsigned_or_badly_signed_webhooks_are_rejected(client):
    assert client.post("/hooks/request-desk", content=b"{}", headers={"Idempotency-Key": "k"}).status_code == 401
    assert post_event(client, ESCALATION, "k1", secret="wrong").status_code == 401


def test_idempotency_key_is_required(client):
    from app.security import sign

    body = b'{"event":"X"}'
    response = client.post("/hooks/request-desk", content=body, headers={"X-Signature": sign(body, "test-secret")})
    assert response.status_code == 400


def test_matching_rules_queue_actions_and_the_worker_runs_them(client, notify_server):
    accepted = post_event(client, ESCALATION, "evt-1")
    assert accepted.status_code == 202
    assert accepted.json()["matched_rules"] == ["escalation-needs-an-admin", "daily-report"]
    assert accepted.json()["queued_actions"] == 3

    assert client.post("/worker/run").json() == {"done": 3, "retry": 0, "failed": 0}

    tasks = client.get("/tasks").json()
    assert [t["title"] for t in tasks] == ["Decide escalated request #12 (EXPENSE) for ana"]
    assert tasks[0]["assignee"] == "admin"
    assert notify_server.calls[0]["text"] == "Request #12 waited too long and is now with an admin."

    event = client.get(f"/events/{accepted.json()['event_id']}").json()
    assert [r["state"] for r in event["runs"]] == ["done", "done", "done"]


def test_a_redelivered_webhook_is_stored_once(client):
    first = post_event(client, ESCALATION, "same-key")
    second = post_event(client, ESCALATION, "same-key")
    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json() == {
        "event_id": first.json()["event_id"],
        "duplicate": True,
        "matched_rules": [],
        "queued_actions": 0,
    }
    assert len(client.get("/events").json()) == 1


def test_failed_notifications_retry_with_backoff_then_give_up(client, notify_server):
    notify_server.status = 503
    post_event(client, ESCALATION, "evt-retry")
    sessions, http = client.app.state.sessions, client.app.state.http

    first = worker.process_due(sessions, http, max_attempts=3)
    assert first == {"done": 2, "retry": 1, "failed": 0}  # task + report succeed, notify waits

    assert worker.process_due(sessions, http, max_attempts=3) == {"done": 0, "retry": 0, "failed": 0}  # not due yet

    later = utcnow() + timedelta(minutes=1)
    assert worker.process_due(sessions, http, max_attempts=3, now=later) == {"done": 0, "retry": 1, "failed": 0}
    much_later = later + timedelta(minutes=5)
    assert worker.process_due(sessions, http, max_attempts=3, now=much_later) == {"done": 0, "retry": 0, "failed": 1}

    runs = client.get("/events").json()[0]["runs"]
    notify = next(r for r in runs if r["action"] == "notify")
    assert notify["state"] == "failed"
    assert notify["attempts"] == 3
    assert "503" in notify["result"]


def test_a_retry_that_succeeds_marks_the_action_done(client, notify_server):
    notify_server.status = 500
    post_event(client, ESCALATION, "evt-recover")
    sessions, http = client.app.state.sessions, client.app.state.http
    worker.process_due(sessions, http, max_attempts=3)

    notify_server.status = 200
    assert worker.process_due(sessions, http, max_attempts=3, now=utcnow() + timedelta(minutes=1))["done"] == 1


def test_tasks_can_be_closed(client):
    post_event(client, ESCALATION, "evt-task")
    client.post("/worker/run")
    task_id = client.get("/tasks").json()[0]["id"]
    assert client.post(f"/tasks/{task_id}/done").json()["done"] is True
    assert client.get("/tasks").json() == []


def test_daily_report_is_a_csv_summary(client):
    post_event(client, ESCALATION, "evt-a")
    post_event(client, {"event": "RULE_AUTO_APPROVED", "requestId": 13, "type": "EXPENSE"}, "evt-b")
    client.post("/worker/run")

    csv = client.get("/reports/daily.csv")
    assert csv.headers["content-type"].startswith("text/csv")
    lines = csv.text.strip().splitlines()
    assert lines[0] == "day,source,event_type,events,actions_done,actions_pending,actions_failed"
    rows = {line.split(",")[2]: line.split(",") for line in lines[1:]}
    assert rows["SLA_ESCALATED"][3:] == ["1", "3", "0", "0"]
    assert rows["RULE_AUTO_APPROVED"][3:] == ["1", "1", "0", "0"]

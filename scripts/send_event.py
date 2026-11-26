"""Send a signed test event to a running Hookflow.

python scripts/send_event.py SLA_ESCALATED requestId=12 type=EXPENSE requester=ana
python scripts/send_event.py RULE_ESCALATED requestId=13 type=EXPENSE --url http://localhost:8000
"""

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.security import sign  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("event", help="event type, e.g. SLA_ESCALATED")
    parser.add_argument("fields", nargs="*", help="payload fields as key=value")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--source", default="request-desk")
    parser.add_argument("--secret", default=os.getenv("HOOKFLOW_SECRET", "dev-secret"))
    args = parser.parse_args()

    payload: dict[str, object] = {"event": args.event}
    for field in args.fields:
        key, _, value = field.partition("=")
        payload[key] = int(value) if value.isdigit() else value
    body = json.dumps(payload).encode()

    response = httpx.post(
        f"{args.url}/hooks/{args.source}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Signature": sign(body, args.secret),
            "Idempotency-Key": str(uuid.uuid4()),
            "X-Event-Type": args.event,
        },
    )
    print(response.status_code, response.text)


if __name__ == "__main__":
    main()

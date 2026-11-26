"""Daily summary with pandas: events per source and type, and how their actions ended."""

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import ActionRun, Event


def daily_summary(session: Session) -> pd.DataFrame:
    rows = session.execute(
        select(Event.received_at, Event.source, Event.event_type, ActionRun.action, ActionRun.state).join(
            ActionRun, ActionRun.event_id == Event.id, isouter=True
        )
    ).all()
    columns = ["day", "source", "event_type", "events", "actions_done", "actions_pending", "actions_failed"]
    if not rows:
        return pd.DataFrame(columns=columns)

    df = pd.DataFrame(rows, columns=["received_at", "source", "event_type", "action", "state"])
    df["day"] = pd.to_datetime(df["received_at"]).dt.date.astype(str)
    events = (
        df.drop_duplicates(subset=["received_at", "source", "event_type"])
        .groupby(["day", "source", "event_type"])
        .size()
        .rename("events")
    )
    states = pd.crosstab([df["day"], df["source"], df["event_type"]], df["state"].fillna("none"))
    summary = pd.concat([events, states], axis=1).fillna(0).reset_index()
    for state in ("done", "pending", "failed"):
        summary[f"actions_{state}"] = summary[state].astype(int) if state in summary else 0
    return summary[columns].sort_values(["day", "source", "event_type"]).reset_index(drop=True)

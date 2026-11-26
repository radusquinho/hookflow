"""Settings from environment variables, with defaults that work for local runs and tests."""

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_url: str
    signing_secret: str
    rules_file: Path
    worker_interval_seconds: float
    max_attempts: int


def load_settings() -> Settings:
    return Settings(
        database_url=os.getenv("HOOKFLOW_DATABASE_URL", "sqlite:///./hookflow.db"),
        signing_secret=os.getenv("HOOKFLOW_SECRET", "dev-secret"),
        rules_file=Path(os.getenv("HOOKFLOW_RULES", Path(__file__).parent.parent / "rules.yml")),
        worker_interval_seconds=float(os.getenv("HOOKFLOW_WORKER_INTERVAL", "5")),
        max_attempts=int(os.getenv("HOOKFLOW_MAX_ATTEMPTS", "5")),
    )

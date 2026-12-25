"""Heartbeat for the Docker healthcheck: `python -m src.healthcheck`.

The scheduler records when it next expects to be heard from, so a day-long sleep
is healthy and a hung run or a missed one is not. Failed sends do not count.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from .config import DATA_DIR
from .state import _write_atomic

logger = logging.getLogger(__name__)

# How long a run may take before the scheduler is considered stuck.
RUN_LIMIT_SECONDS = 2 * 60 * 60


def _path() -> Path:
    return Path(DATA_DIR, "heartbeat")


def beat(idle_seconds: float) -> None:
    """Promise to be heard from again within idle_seconds plus one run."""
    try:
        _write_atomic(_path(), f"{time.time() + idle_seconds + RUN_LIMIT_SECONDS:.0f}\n")
    except OSError as exc:
        logger.warning("Could not write the heartbeat: %s", type(exc).__name__)


def main() -> int:
    try:
        deadline = float(_path().read_text(encoding="utf-8"))
    except OSError, ValueError:
        print("No heartbeat")
        return 1
    if time.time() > deadline:
        print("Heartbeat is overdue")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

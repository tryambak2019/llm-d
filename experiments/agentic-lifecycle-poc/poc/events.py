"""Shared JSON event records for the lifecycle proof of concept."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


_write_lock = threading.Lock()


def emit(name: str, component: str, request_id: str = "", **fields: Any) -> None:
    record = {
        "schema_version": 1,
        "event": name,
        "component": component,
        "request_id": request_id,
        "monotonic_ns": time.monotonic_ns(),
        "wall_time": datetime.now(timezone.utc).isoformat(),
        **fields,
    }
    line = json.dumps(record, sort_keys=True, separators=(",", ":"))
    destination = os.environ.get("POC_EVENT_LOG", "")
    with _write_lock:
        if destination:
            path = Path(destination)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as output:
                output.write(line + "\n")
        print(line, flush=True)

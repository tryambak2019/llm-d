"""Versioned JSON event records shared by the Topology 2 components."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_write_lock = threading.Lock()


def emit(name: str, component: str, **fields: Any) -> None:
    record = {
        "schema_version": 1,
        "event": name,
        "component": component,
        "monotonic_ns": time.monotonic_ns(),
        "wall_time": datetime.now(UTC).isoformat(),
        **fields,
    }
    line = json.dumps(record, sort_keys=True, separators=(",", ":"))
    destination = os.environ.get("TOPOLOGY2_EVENT_LOG", "")
    with _write_lock:
        if destination:
            path = Path(destination)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as output:
                output.write(line + "\n")
        print(line, flush=True)

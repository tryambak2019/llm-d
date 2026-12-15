"""Parse authoritative Substrate lifecycle events for Topology 2 trials."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise


@dataclass(frozen=True)
class LifecycleEvent:
    timestamp: datetime
    actor_name: str
    actor_uid: str
    operation: str
    state: str
    atespace: str = ""
    event_name: str = "ate.actor.state_changed"


def parse_timestamp(value: str) -> datetime:
    value = value.removesuffix("Z")
    if "." in value:
        head, fraction = value.split(".", 1)
        value = f"{head}.{fraction[:6]}"
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def parse_event_line(line: str) -> LifecycleEvent | None:
    start = line.find("{")
    if start < 0:
        return None
    try:
        record = json.loads(line[start:])
    except json.JSONDecodeError:
        return None
    message = record.get("msg")
    event_name = record.get("event_name") or record.get("event")
    if message == "Actor state changed":
        event_name = "ate.actor.state_changed"
    elif message == "Actor crashed":
        event_name = "ate.actor.crashed"
    elif event_name not in {"ate.actor.state_changed", "ate.actor.crashed"}:
        return None
    required = (
        "time",
        "ate.actor.name",
        "ate.actor.uid",
        "ate.actor.operation.name",
        "ate.actor.state",
    )
    if any(key not in record for key in required):
        return None
    return LifecycleEvent(
        timestamp=parse_timestamp(record["time"]),
        actor_name=record["ate.actor.name"],
        actor_uid=record["ate.actor.uid"],
        operation=record["ate.actor.operation.name"],
        state=record["ate.actor.state"],
        atespace=str(record.get("ate.atespace", "")),
        event_name=str(event_name),
    )


def load_events(lines: Iterable[str]) -> list[LifecycleEvent]:
    events = {event for line in lines if (event := parse_event_line(line)) is not None}
    return sorted(
        events, key=lambda event: (event.timestamp, event.actor_uid, event.state)
    )


def summarize_trial(
    events: list[LifecycleEvent],
    actor_names: set[str],
    started_at: datetime,
    qa_completed_at: datetime,
    ended_at: datetime,
) -> dict[str, object]:
    selected = [
        event
        for event in events
        if event.actor_name in actor_names and started_at <= event.timestamp <= ended_at
    ]
    by_actor = {name: [] for name in actor_names}
    for event in selected:
        by_actor[event.actor_name].append(event)

    rows = []
    errors = []
    for actor_name in sorted(actor_names):
        actor_events = sorted(by_actor[actor_name], key=lambda event: event.timestamp)
        durations = {"running": 0.0, "resuming": 0.0, "suspending": 0.0}
        for current, following in pairwise(actor_events):
            if current.state in durations:
                durations[current.state] += max(
                    0.0, (following.timestamp - current.timestamp).total_seconds()
                )
        if actor_events and actor_events[-1].state in durations:
            durations[actor_events[-1].state] += max(
                0.0, (ended_at - actor_events[-1].timestamp).total_seconds()
            )
        if not actor_events:
            errors.append(f"{actor_name}: no lifecycle events")
        elif actor_events[-1].state != "suspended":
            errors.append(
                f"{actor_name}: final state is {actor_events[-1].state}, not suspended"
            )
        if not any(event.state == "running" for event in actor_events):
            errors.append(f"{actor_name}: no running transition")
        rows.append(
            {
                "actor_name": actor_name,
                "running_seconds": round(durations["running"], 6),
                "resuming_seconds": round(durations["resuming"], 6),
                "suspending_seconds": round(durations["suspending"], 6),
                "transition_count": len(actor_events),
            }
        )

    no_wake_events = [
        event for event in selected if started_at <= event.timestamp <= qa_completed_at
    ]
    return {
        "valid": not errors,
        "errors": errors,
        "no_wake_window_transition_count": len(no_wake_events),
        "actor_worker_seconds": round(
            sum(float(row["running_seconds"]) for row in rows), 6
        ),
        "lifecycle_overhead_seconds": round(
            sum(
                float(row["resuming_seconds"]) + float(row["suspending_seconds"])
                for row in rows
            ),
            6,
        ),
        "actors": rows,
    }

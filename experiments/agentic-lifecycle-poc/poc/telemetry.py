"""Parse Substrate actor lifecycle events and derive state residency."""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, TextIO


@dataclass(frozen=True)
class LifecycleEvent:
    timestamp: datetime
    actor_name: str
    actor_uid: str
    operation: str
    state: str


def parse_timestamp(value: str) -> datetime:
    # datetime.fromisoformat accepts at most six fractional digits. Truncating
    # nanoseconds to microseconds changes a derived duration by less than 1 us.
    value = value.removesuffix("Z")
    if "." in value:
        head, fraction = value.split(".", 1)
        value = f"{head}.{fraction[:6]}"
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def parse_event_line(line: str) -> LifecycleEvent | None:
    """Parse either raw JSON or kubectl --prefix output containing JSON."""
    start = line.find("{")
    if start < 0:
        return None
    try:
        record = json.loads(line[start:])
    except json.JSONDecodeError:
        return None
    if record.get("msg") != "Actor state changed":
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
    )


def load_events(lines: Iterable[str]) -> list[LifecycleEvent]:
    events = {event for line in lines if (event := parse_event_line(line)) is not None}
    return sorted(events, key=lambda event: (event.timestamp, event.actor_uid, event.state))


def _seconds(start: datetime, end: datetime) -> float:
    return max(0.0, (end - start).total_seconds())


def summarize_trial(
    events: Iterable[LifecycleEvent],
    actor_names: set[str],
    started_at: datetime,
    ended_at: datetime,
) -> dict[str, object]:
    """Sum completed state intervals within one controlled trial window.

    Trials start and end with every actor suspended, so any unclosed state is
    evidence of missing telemetry or a failed cleanup and makes the trial
    invalid instead of being guessed at.
    """
    selected = [
        event
        for event in events
        if event.actor_name in actor_names and started_at <= event.timestamp <= ended_at
    ]
    by_actor: dict[str, list[LifecycleEvent]] = {name: [] for name in actor_names}
    for event in selected:
        by_actor[event.actor_name].append(event)

    actor_rows = []
    errors = []
    for actor_name in sorted(actor_names):
        actor_events = sorted(by_actor[actor_name], key=lambda event: event.timestamp)
        durations = {"running": 0.0, "resuming": 0.0, "suspending": 0.0}
        for current, following in zip(actor_events, actor_events[1:]):
            if current.state in durations:
                durations[current.state] += _seconds(current.timestamp, following.timestamp)
        if not actor_events:
            errors.append(f"{actor_name}: no lifecycle events in trial window")
        elif actor_events[-1].state != "suspended":
            errors.append(f"{actor_name}: final state is {actor_events[-1].state}, not suspended")
        if not any(event.state == "running" for event in actor_events):
            errors.append(f"{actor_name}: no running transition")
        actor_rows.append(
            {
                "actor_name": actor_name,
                "running_seconds": round(durations["running"], 6),
                "resuming_seconds": round(durations["resuming"], 6),
                "suspending_seconds": round(durations["suspending"], 6),
                "transition_count": len(actor_events),
            }
        )

    return {
        "valid": not errors,
        "errors": errors,
        "actor_worker_seconds": round(sum(row["running_seconds"] for row in actor_rows), 6),
        "lifecycle_overhead_seconds": round(
            sum(row["resuming_seconds"] + row["suspending_seconds"] for row in actor_rows), 6
        ),
        "actors": actor_rows,
    }


def analyze(events: list[LifecycleEvent], manifest: dict[str, object]) -> dict[str, object]:
    trials = []
    for trial in manifest["trials"]:
        summary = summarize_trial(
            events,
            set(trial["actors"]),
            parse_timestamp(trial["started_at"]),
            parse_timestamp(trial["ended_at"]),
        )
        trials.append(trial | summary)
    return {"schema_version": 1, "trials": trials}


def write_csv(result: dict[str, object], output: TextIO) -> None:
    fields = [
        "repetition",
        "arm",
        "actor_count",
        "delay_ms",
        "application_latency_seconds",
        "actor_worker_seconds",
        "lifecycle_overhead_seconds",
        "successful_turns",
        "failed_turns",
        "retrieved_results",
        "notification_attempts",
        "duplicate_notifications",
        "duplicate_application_completions",
        "valid",
    ]
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for trial in result["trials"]:
        evidence = trial.get("evidence", {})
        writer.writerow(
            {
                field: trial.get(field, evidence.get(field))
                for field in fields
            }
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-csv", type=Path, required=True)
    args = parser.parse_args()
    with args.events.open() as event_file:
        events = load_events(event_file)
    result = analyze(events, json.loads(args.manifest.read_text()))
    args.output_json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    with args.output_csv.open("w", newline="") as output:
        write_csv(result, output)


if __name__ == "__main__":
    main()

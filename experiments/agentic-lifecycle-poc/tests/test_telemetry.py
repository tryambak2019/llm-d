from __future__ import annotations

import io
import json
import unittest
from datetime import datetime, timezone

from poc.telemetry import load_events, parse_event_line, summarize_trial, write_csv


def line(at: str, actor: str, state: str, operation: str) -> str:
    record = {
        "time": at,
        "msg": "Actor state changed",
        "ate.actor.name": actor,
        "ate.actor.uid": f"uid-{actor}",
        "ate.actor.operation.name": operation,
        "ate.actor.state": state,
    }
    return f'[pod/ate-api-server/ate-api-server] {json.dumps(record)}'


class TelemetryTest(unittest.TestCase):
    def test_parses_prefixed_nanosecond_event(self):
        event = parse_event_line(line("2026-01-01T00:00:00.123456789Z", "a-1", "running", "resume"))
        self.assertEqual(event.actor_name, "a-1")
        self.assertEqual(event.timestamp.microsecond, 123456)

    def test_deduplicates_and_sums_only_running_residency(self):
        lines = [
            line("2026-01-01T00:00:00Z", "a-1", "resuming", "resume"),
            line("2026-01-01T00:00:01Z", "a-1", "running", "resume"),
            line("2026-01-01T00:00:03Z", "a-1", "suspending", "suspend"),
            line("2026-01-01T00:00:04Z", "a-1", "suspended", "suspend"),
        ]
        events = load_events(lines + lines)
        summary = summarize_trial(
            events,
            {"a-1"},
            datetime(2026, 1, 1, tzinfo=timezone.utc),
            datetime(2026, 1, 1, 0, 0, 5, tzinfo=timezone.utc),
        )
        self.assertTrue(summary["valid"])
        self.assertEqual(summary["actor_worker_seconds"], 2.0)
        self.assertEqual(summary["lifecycle_overhead_seconds"], 2.0)

    def test_missing_terminal_state_invalidates_trial(self):
        events = load_events(
            [
                line("2026-01-01T00:00:00Z", "a-1", "resuming", "resume"),
                line("2026-01-01T00:00:01Z", "a-1", "running", "resume"),
            ]
        )
        summary = summarize_trial(
            events,
            {"a-1"},
            datetime(2026, 1, 1, tzinfo=timezone.utc),
            datetime(2026, 1, 1, 0, 0, 5, tzinfo=timezone.utc),
        )
        self.assertFalse(summary["valid"])

    def test_writes_nested_completion_evidence_to_csv(self):
        output = io.StringIO()
        write_csv(
            {
                "trials": [
                    {
                        "repetition": 1,
                        "arm": "completion-wake",
                        "actor_count": 1,
                        "evidence": {
                            "successful_turns": 1,
                            "failed_turns": 0,
                            "retrieved_results": 1,
                            "notification_attempts": 2,
                            "duplicate_notifications": 1,
                            "duplicate_application_completions": 0,
                        },
                        "valid": True,
                    }
                ]
            },
            output,
        )
        rows = output.getvalue().splitlines()
        self.assertIn("successful_turns", rows[0])
        self.assertIn("notification_attempts", rows[0])
        self.assertIn("completion-wake", rows[1])
        self.assertIn(",1,0,1,2,1,0,True", rows[1])


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime

from poc.lifecycle import load_events, parse_event_line, summarize_trial


def at(second: int) -> datetime:
    return datetime(2026, 12, 11, 18, 0, second, tzinfo=UTC)


def event(second: int, state: str, actor: str = "actor-1") -> str:
    return json.dumps(
        {
            "time": at(second)
            .isoformat(timespec="microseconds")
            .replace("+00:00", "Z"),
            "msg": "Actor state changed",
            "ate.actor.name": actor,
            "ate.actor.uid": f"uid-{actor}",
            "ate.actor.operation.name": "test",
            "ate.actor.state": state,
        }
    )


def crash_event(second: int) -> str:
    record = json.loads(event(second, "crashed"))
    record["msg"] = "Actor crashed"
    record["ate.atespace"] = "team-a"
    return json.dumps(record)


class LifecycleTest(unittest.TestCase):
    def test_parse_prefixed_nanosecond_event(self):
        line = "pod/api " + event(1, "running").replace(".000000Z", ".123456789Z")
        parsed = parse_event_line(line)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.timestamp.microsecond, 123456)
        self.assertEqual(parsed.state, "running")

    def test_selective_trial_has_no_transition_before_qa_completion(self):
        events = load_events(
            [
                event(3, "resuming"),
                event(4, "running"),
                event(7, "suspending"),
                event(8, "suspended"),
            ]
        )
        result = summarize_trial(events, {"actor-1"}, at(0), at(2), at(9))
        self.assertTrue(result["valid"])
        self.assertEqual(result["no_wake_window_transition_count"], 0)
        self.assertEqual(result["actor_worker_seconds"], 3.0)
        self.assertEqual(result["lifecycle_overhead_seconds"], 2.0)

    def test_always_on_records_transition_during_qa(self):
        events = load_events(
            [
                event(1, "resuming"),
                event(2, "running"),
                event(6, "suspending"),
                event(7, "suspended"),
            ]
        )
        result = summarize_trial(events, {"actor-1"}, at(0), at(3), at(8))
        self.assertEqual(result["no_wake_window_transition_count"], 2)

    def test_missing_final_suspend_is_invalid(self):
        events = load_events([event(1, "resuming"), event(2, "running")])
        result = summarize_trial(events, {"actor-1"}, at(0), at(0), at(5))
        self.assertFalse(result["valid"])
        self.assertIn("not suspended", result["errors"][0])
        self.assertEqual(result["actor_worker_seconds"], 3.0)

    def test_deduplicates_events_from_multiple_api_pods(self):
        record = event(1, "running")
        self.assertEqual(len(load_events([record, record])), 1)

    def test_parses_existing_substrate_crash_event(self):
        parsed = parse_event_line(crash_event(1))
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.event_name, "ate.actor.crashed")
        self.assertEqual(parsed.atespace, "team-a")


if __name__ == "__main__":
    unittest.main()

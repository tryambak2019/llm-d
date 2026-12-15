from __future__ import annotations

import unittest
from datetime import UTC, datetime

from poc.identity import AuthenticatedActor
from poc.lifecycle import LifecycleEvent
from poc.lifecycle_adapter import (
    ActorSnapshot,
    LifecycleAdapter,
    MemoryActorStateSource,
    MemoryRouterAccounting,
)


def actor(uid="uid-1", name="agent-1"):
    return AuthenticatedActor(
        issuer="https://idp.ate-system.svc",
        atespace="team-a",
        actor_name=name,
        actor_uid=uid,
        subject=f"actor/team-a/{name}",
        token_id="token-1",
    )


def snapshot(state, uid="uid-1", name="agent-1"):
    return ActorSnapshot("team-a", name, uid, state)


def event(state="suspended", uid="uid-1"):
    return LifecycleEvent(
        timestamp=datetime(2026, 12, 14, tzinfo=UTC),
        actor_name="agent-1",
        actor_uid=uid,
        operation="test",
        state=state,
        atespace="team-a",
    )


class LifecycleAdapterTest(unittest.TestCase):
    def setUp(self):
        self.source = MemoryActorStateSource([snapshot("running")])
        self.router = MemoryRouterAccounting()
        self.adapter = LifecycleAdapter(self.source, self.router)
        self.binding = self.adapter.bind(actor(), "thread-1")

    def test_bind_uses_authoritative_running_state(self):
        self.assertEqual(self.router.states[self.binding.session_key], "active")

    def test_duplicate_and_reordered_events_are_idempotent(self):
        self.source.put(snapshot("suspended"))
        self.adapter.consume(event("suspended"))
        self.adapter.consume(event("suspended"))
        self.adapter.consume(event("running"))  # stale event; source still suspended
        self.assertEqual(self.router.states[self.binding.session_key], "idle")
        self.assertEqual(
            [state for _, state in self.router.transitions], ["active", "idle"]
        )

    def test_missed_event_is_repaired_by_periodic_reconciliation(self):
        self.source.put(snapshot("suspended"))
        self.adapter.reconcile_all()
        self.assertEqual(self.router.states[self.binding.session_key], "idle")

    def test_deleted_actor_releases_accounting(self):
        self.source.delete("team-a", "agent-1")
        self.adapter.consume(event("deleted"))
        self.assertEqual(self.router.states[self.binding.session_key], "released")

    def test_recreated_actor_uid_cannot_inherit_old_session(self):
        self.source.put(snapshot("running", uid="uid-2"))
        self.adapter.reconcile_all()
        self.assertEqual(self.router.states[self.binding.session_key], "released")

    def test_crash_event_uses_authoritative_crashed_state(self):
        self.source.put(snapshot("ACTOR_STATE_CRASHED"))
        self.adapter.consume(event("crashed"))
        self.assertEqual(self.router.states[self.binding.session_key], "released")

    def test_one_actor_can_have_independent_conversation_sessions(self):
        second = self.adapter.bind(actor(), "thread-2")
        self.assertNotEqual(self.binding.session_key, second.session_key)
        self.assertEqual(self.router.states[second.session_key], "active")


if __name__ == "__main__":
    unittest.main()

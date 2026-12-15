"""Bridge authoritative Agent Substrate state into llm-d session accounting.

Lifecycle events are wakeups, not a durable source of truth.  Every event and
every periodic repair reads the authoritative actor state before changing the
router ledger.  This is the intentional replacement for a new signal bus in
the single-cluster Topology 2 validation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from .identity import AuthenticatedActor
from .lifecycle import LifecycleEvent


ACTIVE_STATES = frozenset({"resuming", "running"})
IDLE_STATES = frozenset({"suspending", "suspended"})
TERMINAL_STATES = frozenset({"crashed", "deleted"})


@dataclass(frozen=True)
class ActorSnapshot:
    atespace: str
    actor_name: str
    actor_uid: str
    state: str


class ActorStateSource(Protocol):
    def get_actor(self, atespace: str, actor_name: str) -> ActorSnapshot | None: ...

    def list_actors(self) -> Iterable[ActorSnapshot]: ...


class RouterSessionAccounting(Protocol):
    """Smallest missing llm-d-router integration seam.

    Implementations should map these calls onto the existing agent-identity,
    session-affinity, and thunder-agent ledger.  No KV movement is implied.
    """

    def mark_active(self, session_key: str) -> None: ...

    def mark_idle(self, session_key: str) -> None: ...

    def release(self, session_key: str) -> None: ...


@dataclass(frozen=True)
class SessionBinding:
    atespace: str
    actor_name: str
    actor_uid: str
    session_key: str


class LifecycleAdapter:
    def __init__(
        self, source: ActorStateSource, accounting: RouterSessionAccounting
    ) -> None:
        self._source = source
        self._accounting = accounting
        self._bindings: dict[str, SessionBinding] = {}

    def bind(
        self, actor: AuthenticatedActor, conversation_session_id: str
    ) -> SessionBinding:
        session_key = actor.session_key(conversation_session_id)
        existing = self._bindings.get(session_key)
        binding = SessionBinding(
            atespace=actor.atespace,
            actor_name=actor.actor_name,
            actor_uid=actor.actor_uid,
            session_key=session_key,
        )
        if existing is not None and existing != binding:
            raise ValueError("session key is already bound to another actor")
        self._bindings[session_key] = binding
        self.reconcile_binding(binding)
        return binding

    def consume(self, event: LifecycleEvent) -> None:
        """Use an existing Substrate event only as a reconciliation trigger."""
        for binding in tuple(self._bindings.values()):
            if binding.actor_uid != event.actor_uid:
                continue
            if event.atespace and event.atespace != binding.atespace:
                continue
            self.reconcile_binding(binding)

    def reconcile_all(self) -> None:
        """Repair missed events and restarts from authoritative actor state."""
        snapshots = {
            (snapshot.atespace, snapshot.actor_name): snapshot
            for snapshot in self._source.list_actors()
        }
        for binding in tuple(self._bindings.values()):
            self._apply(binding, snapshots.get((binding.atespace, binding.actor_name)))

    def reconcile_binding(self, binding: SessionBinding) -> None:
        self._apply(
            binding,
            self._source.get_actor(binding.atespace, binding.actor_name),
        )

    def _apply(
        self, binding: SessionBinding, snapshot: ActorSnapshot | None
    ) -> None:
        # A missing actor or a recreated actor with another UID terminates the
        # old binding.  Actor names are not incarnation identities.
        if snapshot is None or snapshot.actor_uid != binding.actor_uid:
            self._accounting.release(binding.session_key)
            return
        state = snapshot.state.lower().removeprefix("actor_state_")
        if state in ACTIVE_STATES:
            self._accounting.mark_active(binding.session_key)
        elif state in IDLE_STATES:
            self._accounting.mark_idle(binding.session_key)
        elif state in TERMINAL_STATES:
            self._accounting.release(binding.session_key)
        else:
            # Unknown states are fail-closed for admission, but retained for a
            # later authoritative repair rather than destructively released.
            self._accounting.mark_idle(binding.session_key)


class MemoryActorStateSource:
    """Deterministic zero-GPU source used by the protocol gate."""

    def __init__(self, snapshots: Iterable[ActorSnapshot] = ()) -> None:
        self.snapshots: dict[tuple[str, str], ActorSnapshot] = {
            (snapshot.atespace, snapshot.actor_name): snapshot
            for snapshot in snapshots
        }

    def get_actor(self, atespace: str, actor_name: str) -> ActorSnapshot | None:
        return self.snapshots.get((atespace, actor_name))

    def list_actors(self) -> Iterable[ActorSnapshot]:
        return tuple(self.snapshots.values())

    def put(self, snapshot: ActorSnapshot) -> None:
        self.snapshots[(snapshot.atespace, snapshot.actor_name)] = snapshot

    def delete(self, atespace: str, actor_name: str) -> None:
        self.snapshots.pop((atespace, actor_name), None)


class MemoryRouterAccounting:
    """Idempotent model of the existing router session ledger."""

    def __init__(self) -> None:
        self.states: dict[str, str] = {}
        self.transitions: list[tuple[str, str]] = []

    def _set(self, session_key: str, state: str) -> None:
        if self.states.get(session_key) == state:
            return
        self.states[session_key] = state
        self.transitions.append((session_key, state))

    def mark_active(self, session_key: str) -> None:
        self._set(session_key, "active")

    def mark_idle(self, session_key: str) -> None:
        self._set(session_key, "idle")

    def release(self, session_key: str) -> None:
        self._set(session_key, "released")


def state_counts(states: Mapping[str, str]) -> dict[str, int]:
    return {
        state: sum(value == state for value in states.values())
        for state in ("active", "idle", "released")
    }

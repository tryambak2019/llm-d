"""Deterministic zero-GPU model of the Topology 2 cross-plane protocol."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable


PROTOCOL_VERSION = 1


class SignalType(StrEnum):
    SESSION_WAITS = "session_waits"
    TOOL_CALL_STARTED = "tool_call_started"
    TURN_ENDED = "turn_ended"
    INFERENCE_POOL_SATURATION = "inference_pool_saturation"
    ACTOR_SUSPENDED = "actor_suspended"
    ACTOR_RESUMING = "actor_resuming"
    ACTOR_CLOSED = "actor_closed"


ROUTER_SIGNALS = frozenset(
    {
        SignalType.SESSION_WAITS,
        SignalType.TOOL_CALL_STARTED,
        SignalType.TURN_ENDED,
        SignalType.INFERENCE_POOL_SATURATION,
    }
)
SUBSTRATE_SIGNALS = frozenset(
    {
        SignalType.ACTOR_SUSPENDED,
        SignalType.ACTOR_RESUMING,
        SignalType.ACTOR_CLOSED,
    }
)


@dataclass(frozen=True)
class ActorIdentity:
    atespace: str
    actor_name: str
    actor_uid: str

    def __post_init__(self) -> None:
        if not all((self.atespace, self.actor_name, self.actor_uid)):
            raise ValueError("complete actor identity is required")


@dataclass(frozen=True)
class SessionKey:
    identity: ActorIdentity
    leaf: str

    def __post_init__(self) -> None:
        if not self.leaf:
            raise ValueError("session leaf is required")

    @property
    def opaque(self) -> str:
        digest = hashlib.sha256()
        for part in (
            "llm-d-agent-substrate-key-v1",
            self.identity.atespace,
            self.identity.actor_uid,
            "session",
            self.leaf,
        ):
            encoded = part.encode()
            digest.update(f"{len(encoded)}:".encode())
            digest.update(encoded)
        return "as1:" + base64.urlsafe_b64encode(digest.digest()).decode().rstrip("=")


@dataclass(frozen=True)
class Signal:
    signal_id: str
    publisher: str
    sequence: int
    signal_type: SignalType
    session: SessionKey
    payload: dict[str, Any]
    protocol_version: int = PROTOCOL_VERSION

    def __post_init__(self) -> None:
        if self.protocol_version != PROTOCOL_VERSION:
            raise ValueError("unsupported protocol version")
        if not self.signal_id or not self.publisher or self.sequence < 1:
            raise ValueError("signal identity, publisher, and positive sequence are required")
        expected = "router" if self.signal_type in ROUTER_SIGNALS else "substrate"
        if self.publisher != expected:
            raise ValueError(f"{self.signal_type} must be published by {expected}")


class ActorJWT:
    """Small HS256 model of the egress-to-Gateway actor credential contract."""

    def __init__(self, secret: bytes, issuer: str = "agent-substrate") -> None:
        if not secret:
            raise ValueError("JWT secret is required")
        self._secret = secret
        self._issuer = issuer

    @staticmethod
    def _encode(value: bytes) -> str:
        return base64.urlsafe_b64encode(value).decode().rstrip("=")

    @staticmethod
    def _decode(value: str) -> bytes:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))

    def issue(self, identity: ActorIdentity, audience: str, expires_at: int) -> str:
        header = self._encode(b'{"alg":"HS256","typ":"JWT"}')
        claims = self._encode(
            json.dumps(
                {
                    "iss": self._issuer,
                    "aud": audience,
                    "exp": expires_at,
                    "atespace": identity.atespace,
                    "actor_name": identity.actor_name,
                    "actor_uid": identity.actor_uid,
                },
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
        )
        signed = f"{header}.{claims}".encode()
        signature = self._encode(hmac.digest(self._secret, signed, "sha256"))
        return f"{header}.{claims}.{signature}"

    def verify(self, token: str, audience: str, now: int) -> ActorIdentity:
        try:
            header, claims, signature = token.split(".")
            signed = f"{header}.{claims}".encode()
            expected = hmac.digest(self._secret, signed, "sha256")
            if not hmac.compare_digest(expected, self._decode(signature)):
                raise ValueError("actor JWT signature is invalid")
            header_value = json.loads(self._decode(header))
            claim_value = json.loads(self._decode(claims))
        except (ValueError, TypeError, binascii.Error, json.JSONDecodeError) as error:
            raise ValueError("actor JWT is invalid") from error
        if header_value != {"alg": "HS256", "typ": "JWT"}:
            raise ValueError("actor JWT algorithm is invalid")
        if claim_value.get("iss") != self._issuer:
            raise ValueError("actor JWT issuer is invalid")
        if claim_value.get("aud") != audience:
            raise ValueError("actor JWT audience is invalid")
        if not isinstance(claim_value.get("exp"), int) or claim_value["exp"] <= now:
            raise ValueError("actor JWT is expired")
        return ActorIdentity(
            atespace=claim_value.get("atespace", ""),
            actor_name=claim_value.get("actor_name", ""),
            actor_uid=claim_value.get("actor_uid", ""),
        )


class TrustedGateway:
    """Verifies actor credentials and replaces all caller identity headers."""

    HEADER_NAMES = (
        "x-llm-d-agent-substrate-atespace",
        "x-llm-d-agent-substrate-actor-name",
        "x-llm-d-agent-substrate-actor-uid",
    )

    def __init__(self, verifier: ActorJWT, audience: str) -> None:
        self._verifier = verifier
        self._audience = audience

    def authenticate(
        self, token: str, caller_headers: dict[str, str], now: int
    ) -> tuple[ActorIdentity, dict[str, str]]:
        identity = self._verifier.verify(token, self._audience, now)
        headers = {
            key.lower(): value
            for key, value in caller_headers.items()
            if key.lower() not in self.HEADER_NAMES
        }
        headers.update(
            {
                self.HEADER_NAMES[0]: identity.atespace,
                self.HEADER_NAMES[1]: identity.actor_name,
                self.HEADER_NAMES[2]: identity.actor_uid,
            }
        )
        return identity, headers


class SignalPublisher:
    def __init__(self, publisher: str) -> None:
        if publisher not in {"router", "substrate"}:
            raise ValueError("unknown signal publisher")
        self.publisher = publisher
        self.sequence = 0

    def make(
        self, signal_type: SignalType, session: SessionKey, payload: dict[str, Any]
    ) -> Signal:
        self.sequence += 1
        return Signal(
            signal_id=f"{self.publisher}-{self.sequence}",
            publisher=self.publisher,
            sequence=self.sequence,
            signal_type=signal_type,
            session=session,
            payload=payload,
        )


class SignalStream:
    """Synchronous advisory stream with duplicate and gap detection."""

    def __init__(self) -> None:
        self._consumers: dict[str, Callable[[Signal], None]] = {}
        self._seen: set[str] = set()
        self._last_sequence: dict[str, int] = {}
        self.audit: list[dict[str, Any]] = []
        self.gaps: list[dict[str, int | str]] = []

    def subscribe(self, publisher: str, consumer: Callable[[Signal], None]) -> None:
        self._consumers[publisher] = consumer

    def publish(self, signal: Signal) -> None:
        if signal.signal_id in self._seen:
            self.audit.append({"signal_id": signal.signal_id, "result": "duplicate"})
            return
        previous = self._last_sequence.get(signal.publisher, 0)
        if signal.sequence > previous + 1:
            self.gaps.append(
                {
                    "publisher": signal.publisher,
                    "expected": previous + 1,
                    "observed": signal.sequence,
                }
            )
        if signal.sequence <= previous:
            self.audit.append({"signal_id": signal.signal_id, "result": "stale"})
            return
        self._seen.add(signal.signal_id)
        self._last_sequence[signal.publisher] = signal.sequence
        self.audit.append(
            {
                "signal_id": signal.signal_id,
                "signal_type": signal.signal_type,
                "publisher": signal.publisher,
                "result": "delivered",
            }
        )
        self._consumers[signal.publisher](signal)


class FakeKVController:
    def __init__(self) -> None:
        self.state: dict[str, str] = {}
        self.operations: list[dict[str, str]] = []
        self._processed: set[str] = set()

    def apply(self, signal: Signal) -> None:
        if signal.signal_id in self._processed:
            return
        self._processed.add(signal.signal_id)
        session = signal.session.opaque
        operation = {
            SignalType.ACTOR_SUSPENDED: "demote",
            SignalType.ACTOR_RESUMING: "prefetch",
            SignalType.ACTOR_CLOSED: "release",
        }[signal.signal_type]
        desired = {"demote": "cpu", "prefetch": "gpu", "release": None}[operation]
        if self.state.get(session) == desired or (
            desired is None and session not in self.state
        ):
            return
        if desired is None:
            self.state.pop(session, None)
        else:
            self.state[session] = desired
        self.operations.append(
            {"operation": operation, "session": session, "cause": signal.signal_id}
        )

    def reconcile(self, session: SessionKey, actor_state: str, cause: str) -> None:
        """Apply an authoritative Get/List result after a stream gap."""
        signal_type = {
            "suspended": SignalType.ACTOR_SUSPENDED,
            "resuming": SignalType.ACTOR_RESUMING,
            "running": SignalType.ACTOR_RESUMING,
            "closed": SignalType.ACTOR_CLOSED,
            "crashed": SignalType.ACTOR_CLOSED,
            "deleting": SignalType.ACTOR_CLOSED,
        }.get(actor_state)
        if signal_type is None:
            raise ValueError(f"unsupported authoritative actor state: {actor_state}")
        self.apply(
            Signal(
                signal_id=cause,
                publisher="substrate",
                sequence=1,
                signal_type=signal_type,
                session=session,
                payload={"reconciled": True},
            )
        )


class FakeSubstratePolicy:
    """Consumes router facts and alone decides actor suspend/resume state."""

    def __init__(self, publish: Callable[[Signal], None], wait_threshold_ms: int = 100) -> None:
        self._publish = publish
        self._publisher = SignalPublisher("substrate")
        self._wait_threshold_ms = wait_threshold_ms
        self._saturated = False
        self._held: dict[str, SessionKey] = {}
        self.actor_state: dict[str, str] = {}
        self.decisions: list[dict[str, str]] = []

    def _transition(
        self, session: SessionKey, state: str, signal_type: SignalType, cause: str
    ) -> None:
        self.actor_state[session.opaque] = state
        emitted = self._publisher.make(signal_type, session, {"cause": cause})
        self.decisions.append(
            {"decision": state, "session": session.opaque, "cause": cause}
        )
        self._publish(emitted)

    def consume(self, signal: Signal) -> None:
        if signal.signal_type == SignalType.SESSION_WAITS:
            estimate = signal.payload.get("wait_estimate_ms")
            if isinstance(estimate, int) and estimate >= self._wait_threshold_ms:
                self._transition(
                    signal.session,
                    "suspended",
                    SignalType.ACTOR_SUSPENDED,
                    signal.signal_id,
                )
        elif signal.signal_type == SignalType.TOOL_CALL_STARTED:
            if self._saturated:
                self._held[signal.session.opaque] = signal.session
                self.decisions.append(
                    {
                        "decision": "resume_held",
                        "session": signal.session.opaque,
                        "cause": signal.signal_id,
                    }
                )
            else:
                self._transition(
                    signal.session,
                    "resuming",
                    SignalType.ACTOR_RESUMING,
                    signal.signal_id,
                )
        elif signal.signal_type == SignalType.TURN_ENDED:
            self.decisions.append(
                {
                    "decision": "turn_ended:" + str(signal.payload.get("reason", "")),
                    "session": signal.session.opaque,
                    "cause": signal.signal_id,
                }
            )
        elif signal.signal_type == SignalType.INFERENCE_POOL_SATURATION:
            self._saturated = bool(signal.payload.get("saturated"))
            if not self._saturated:
                held = list(self._held.values())
                self._held.clear()
                for session in held:
                    self._transition(
                        session,
                        "resuming",
                        SignalType.ACTOR_RESUMING,
                        signal.signal_id,
                    )

    def close(self, session: SessionKey, reason: str) -> None:
        self._transition(
            session,
            "closed",
            SignalType.ACTOR_CLOSED,
            reason,
        )


class ProtocolRuntime:
    def __init__(self) -> None:
        self.stream = SignalStream()
        self.kv = FakeKVController()
        self.policy = FakeSubstratePolicy(self.stream.publish)
        self.router = SignalPublisher("router")
        self.stream.subscribe("router", self.policy.consume)
        self.stream.subscribe("substrate", self.kv.apply)

    def send(
        self, signal_type: SignalType, session: SessionKey, payload: dict[str, Any]
    ) -> Signal:
        signal = self.router.make(signal_type, session, payload)
        self.stream.publish(signal)
        return signal

    def reconcile_actor(self, session: SessionKey, actor_state: str) -> None:
        """Recover router KV state from an authoritative Substrate read."""
        self.kv.reconcile(
            session,
            actor_state,
            f"reconcile-{session.opaque}-{actor_state}",
        )


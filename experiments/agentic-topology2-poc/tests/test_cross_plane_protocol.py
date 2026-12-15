from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from poc.cross_plane_protocol import (
    ActorIdentity,
    ActorJWT,
    ProtocolRuntime,
    SessionKey,
    Signal,
    SignalType,
    TrustedGateway,
)


class CrossPlaneProtocolTest(unittest.TestCase):
    def setUp(self):
        self.identity = ActorIdentity("tenant-a", "actor-a", "uid-a")
        self.session = SessionKey(self.identity, "conversation-a")

    def test_gateway_replaces_spoofable_headers_after_verification(self):
        verifier = ActorJWT(b"secret")
        gateway = TrustedGateway(verifier, "gateway")
        token = verifier.issue(self.identity, "gateway", 200)
        identity, headers = gateway.authenticate(
            token,
            {
                "X-LLM-D-Agent-Substrate-Atespace": "forged",
                "x-other": "preserved",
            },
            100,
        )
        self.assertEqual(identity, self.identity)
        self.assertEqual(headers["x-other"], "preserved")
        self.assertEqual(
            headers["x-llm-d-agent-substrate-atespace"], "tenant-a"
        )

    def test_gateway_rejects_forged_expired_and_wrong_audience_tokens(self):
        verifier = ActorJWT(b"secret")
        token = verifier.issue(self.identity, "gateway", 200)
        with self.assertRaises(ValueError):
            verifier.verify(token[:-1] + "A", "gateway", 100)
        with self.assertRaises(ValueError):
            verifier.verify(token, "gateway", 200)
        with self.assertRaises(ValueError):
            verifier.verify(token, "other", 100)

    def test_session_key_separates_tenant_uid_and_leaf(self):
        values = {
            self.session.opaque,
            SessionKey(ActorIdentity("tenant-b", "actor-a", "uid-a"), "conversation-a").opaque,
            SessionKey(ActorIdentity("tenant-a", "actor-a", "uid-b"), "conversation-a").opaque,
            SessionKey(self.identity, "conversation-b").opaque,
        }
        self.assertEqual(len(values), 4)

    def test_code_matches_the_versioned_signal_contract(self):
        contract = json.loads(
            (Path(__file__).parents[1] / "cross-plane-signal-contract.json").read_text()
        )
        self.assertEqual(contract["schema_version"], 1)
        self.assertEqual(
            [signal["name"] for signal in contract["signals"]],
            [signal.value for signal in SignalType],
        )
        self.assertEqual(
            [signal["number"] for signal in contract["signals"]],
            list(range(1, 8)),
        )

    def test_lock_pins_the_protocol_contract(self):
        root = Path(__file__).parents[1]
        contract_bytes = (root / "cross-plane-signal-contract.json").read_bytes()
        lock = json.loads((root / "topology2-lock.json").read_text())
        self.assertEqual(
            lock["protocol_contract_sha256"],
            hashlib.sha256(contract_bytes).hexdigest(),
        )

    def test_protocol_closes_the_suspend_resume_release_loop(self):
        runtime = ProtocolRuntime()
        runtime.send(
            SignalType.SESSION_WAITS,
            self.session,
            {"wait_estimate_ms": 500},
        )
        runtime.send(
            SignalType.TOOL_CALL_STARTED,
            self.session,
            {"tool_call_id": "call-a"},
        )
        runtime.send(
            SignalType.TURN_ENDED,
            self.session,
            {"reason": "completed"},
        )
        runtime.policy.close(self.session, "actor_crashed")
        self.assertEqual(
            [operation["operation"] for operation in runtime.kv.operations],
            ["demote", "prefetch", "release"],
        )
        self.assertNotIn(self.session.opaque, runtime.kv.state)

    def test_saturation_holds_resume_until_capacity_returns(self):
        runtime = ProtocolRuntime()
        runtime.send(
            SignalType.SESSION_WAITS, self.session, {"wait_estimate_ms": 500}
        )
        runtime.send(
            SignalType.INFERENCE_POOL_SATURATION,
            self.session,
            {"saturated": True},
        )
        runtime.send(
            SignalType.TOOL_CALL_STARTED,
            self.session,
            {"tool_call_id": "call-a"},
        )
        self.assertEqual(runtime.policy.actor_state[self.session.opaque], "suspended")
        runtime.send(
            SignalType.INFERENCE_POOL_SATURATION,
            self.session,
            {"saturated": False},
        )
        self.assertEqual(runtime.policy.actor_state[self.session.opaque], "resuming")

    def test_stream_rejects_duplicate_and_stale_delivery_and_detects_gap(self):
        runtime = ProtocolRuntime()
        first = runtime.router.make(
            SignalType.TURN_ENDED, self.session, {"reason": "completed"}
        )
        runtime.stream.publish(first)
        runtime.stream.publish(first)
        third = Signal(
            signal_id="router-3",
            publisher="router",
            sequence=3,
            signal_type=SignalType.TURN_ENDED,
            session=self.session,
            payload={"reason": "completed"},
        )
        runtime.stream.publish(third)
        stale = Signal(
            signal_id="router-stale",
            publisher="router",
            sequence=2,
            signal_type=SignalType.TURN_ENDED,
            session=self.session,
            payload={"reason": "completed"},
        )
        runtime.stream.publish(stale)
        self.assertEqual(len(runtime.stream.gaps), 1)
        self.assertEqual(
            [entry["result"] for entry in runtime.stream.audit],
            ["delivered", "duplicate", "delivered", "stale"],
        )

    def test_authoritative_reconciliation_recovers_kv_after_gap(self):
        runtime = ProtocolRuntime()
        runtime.router.make(
            SignalType.TURN_ENDED, self.session, {"reason": "dropped"}
        )
        runtime.stream.publish(
            runtime.router.make(
                SignalType.TURN_ENDED, self.session, {"reason": "observed"}
            )
        )
        self.assertEqual(len(runtime.stream.gaps), 1)
        runtime.reconcile_actor(self.session, "suspended")
        self.assertEqual(runtime.kv.state[self.session.opaque], "cpu")
        self.assertEqual(runtime.kv.operations[-1]["operation"], "demote")

    def test_reconciliation_is_desired_state_idempotent(self):
        runtime = ProtocolRuntime()
        runtime.reconcile_actor(self.session, "suspended")
        runtime.reconcile_actor(self.session, "suspended")
        self.assertEqual(len(runtime.kv.operations), 1)


if __name__ == "__main__":
    unittest.main()


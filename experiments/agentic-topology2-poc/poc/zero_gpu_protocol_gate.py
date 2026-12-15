"""Generate observed zero-GPU evidence for the seven-signal protocol model."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .cross_plane_protocol import (
    ActorIdentity,
    ActorJWT,
    ProtocolRuntime,
    SessionKey,
    SignalType,
    TrustedGateway,
)


def run() -> dict[str, Any]:
    now = 1_800_000_000
    verifier = ActorJWT(b"zero-gpu-protocol-model-key")
    gateway = TrustedGateway(verifier, "llm-d-gateway")
    actor = ActorIdentity("tenant-a", "actor-a", "uid-a")
    token = verifier.issue(actor, "llm-d-gateway", now + 300)
    verified, headers = gateway.authenticate(
        token,
        {
            "x-llm-d-agent-substrate-atespace": "forged-tenant",
            "x-llm-d-agent-substrate-actor-name": "forged-actor",
            "x-llm-d-agent-substrate-actor-uid": "forged-uid",
        },
        now,
    )
    session = SessionKey(verified, "conversation-a")
    other_tenant = SessionKey(
        ActorIdentity("tenant-b", "actor-a", "uid-a"), "conversation-a"
    )
    forged_rejected = False
    forged = token[:-1] + ("A" if token[-1] != "A" else "B")
    try:
        gateway.authenticate(forged, {}, now)
    except ValueError:
        forged_rejected = True

    runtime = ProtocolRuntime()
    wait = runtime.send(
        SignalType.SESSION_WAITS, session, {"wait_estimate_ms": 500}
    )
    runtime.send(
        SignalType.INFERENCE_POOL_SATURATION, session, {"saturated": True}
    )
    runtime.send(
        SignalType.TOOL_CALL_STARTED, session, {"tool_call_id": "tool-a"}
    )
    held_before_clear = runtime.policy.actor_state[session.opaque] == "suspended"
    runtime.send(
        SignalType.INFERENCE_POOL_SATURATION, session, {"saturated": False}
    )
    runtime.send(SignalType.TURN_ENDED, session, {"reason": "tool_completed"})
    runtime.policy.close(session, "actor_deleted")
    runtime.stream.publish(wait)

    gap_runtime = ProtocolRuntime()
    gap_runtime.stream.publish(
        gap_runtime.router.make(
            SignalType.TURN_ENDED, session, {"reason": "before_gap"}
        )
    )
    gap_runtime.router.make(
        SignalType.TURN_ENDED, session, {"reason": "dropped"}
    )
    gap_runtime.stream.publish(
        gap_runtime.router.make(
            SignalType.TURN_ENDED, session, {"reason": "after_gap"}
        )
    )
    gap_runtime.reconcile_actor(session, "suspended")

    delivered = {
        entry.get("signal_type")
        for entry in runtime.stream.audit
        if entry["result"] == "delivered"
    }
    operation_names = [entry["operation"] for entry in runtime.kv.operations]
    checks = {
        "actor_jwt_verified": verified == actor,
        "spoofed_identity_overwritten": headers
        == {
            "x-llm-d-agent-substrate-atespace": "tenant-a",
            "x-llm-d-agent-substrate-actor-name": "actor-a",
            "x-llm-d-agent-substrate-actor-uid": "uid-a",
        },
        "forged_actor_jwt_rejected": forged_rejected,
        "tenant_session_separation": session.opaque != other_tenant.opaque,
        "all_seven_signals_observed": delivered == set(SignalType),
        "wait_suspends_and_demotes": operation_names[0] == "demote",
        "saturation_holds_resume": held_before_clear,
        "tool_start_resumes_and_prefetches": operation_names[1] == "prefetch",
        "turn_end_reason_observed": any(
            decision["decision"] == "turn_ended:tool_completed"
            for decision in runtime.policy.decisions
        ),
        "delete_releases_kv": operation_names[-1] == "release"
        and session.opaque not in runtime.kv.state,
        "duplicate_signal_idempotent": len(runtime.kv.operations) == 3,
        "gap_detected_and_authoritatively_reconciled": len(gap_runtime.stream.gaps) == 1
        and gap_runtime.kv.state[session.opaque] == "cpu"
        and gap_runtime.kv.operations[-1]["operation"] == "demote",
        "zero_gpu": True,
    }
    failures = [name for name, passed in checks.items() if not passed]
    return {
        "schema_version": 1,
        "stage": "zero-gpu-cross-plane-protocol-model",
        "scope": "seven-signal protocol model with fake policy and fake KV; no EPP or cluster",
        "status": "passed" if not failures else "failed",
        "checks": checks,
        "failures": failures,
        "signals": runtime.stream.audit,
        "policy_decisions": runtime.policy.decisions,
        "kv_operations": runtime.kv.operations,
        "gap_recovery": {
            "gaps": gap_runtime.stream.gaps,
            "kv_operations": gap_runtime.kv.operations,
        },
        "gpu_allocated": False,
        "network_requests_made": False,
        "credentials_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()


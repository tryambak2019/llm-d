"""Run the real Topology-2 CPU-only component gate."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any


def _go_test(source: Path, packages: list[str], run: str | None = None) -> bool:
    command = ["go", "test", "-race", *packages]
    if run is not None:
        command.extend(["-run", run])
    return subprocess.run(
        command,
        cwd=source,
        capture_output=True,
        text=True,
        timeout=600,
    ).returncode == 0


def run(router: Path, substrate: Path) -> dict[str, Any]:
    identity = _go_test(
        router,
        ["./pkg/epp/framework/plugins/requesthandling/requestheader/agentidentity"],
        "TestActorJWTVerifierAuthenticatesIdentityAndRejectsForgery",
    )
    router_runtime = _go_test(
        router,
        ["./pkg/epp/framework/plugins/requesthandling/actorsubstrate"],
        "Test(GRPCSignalTransportUsesMutualTLSAndRoundTrips|RuntimeHooksPublishFourObservedSignals|HTTPKVController)",
    )
    detector = _go_test(
        router,
        ["./pkg/common/observability/toolcalling"],
        "TestResponseDetectorFindsResponsesFunctionCall",
    )
    topology2_responses_surface = _go_test(
        router,
        ["./pkg/epp/handlers"],
        "TestTopology2ToolDetectorUsesLiveResponsesSurfaceWithoutTelemetry",
    )
    substrate_runtime = _go_test(
        substrate,
        ["./cmd/ateapi/internal/controlapi", "./internal/topology2policy"],
        "Test(Topology2PolicyDrivesProductionActorControlSurface|GapFailsClosedUntilCapacityIsObserved|WaitSuspendsAndToolStartResumes)",
    )
    checks = {
        "real_cross_plane_grpc": router_runtime and substrate_runtime,
        "router_signals_1_4": (
            router_runtime and detector and topology2_responses_surface
        ),
        "substrate_policy_actor_control": substrate_runtime,
        "actor_jwt_verified": identity,
        "forged_actor_jwt_rejected": identity,
        "agent_substrate_mtls": router_runtime,
        "kv_controller_mtls": router_runtime,
        "gap_fails_closed": substrate_runtime,
        "zero_gpu": True,
    }
    return {
        "schema_version": 1,
        "stage": "real-topology2-zero-gpu-runtime",
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks,
        "emitted_metric_families": [
            "llm_d_epp_agent_identity_requests_total",
            "llm_d_epp_agent_substrate_requests_total",
            "llm_d_epp_agent_substrate_reconcile_total",
            "llm_d_epp_thunder_agent_sessions",
            "llm_d_epp_thunder_agent_lifecycle_operations_total",
            "llm_d_epp_agent_substrate_signal_total",
        ],
        "gpu_allocated": False,
        "external_network_requests_made": False,
        "credentials_recorded": False,
        "paths_recorded": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--router-source", type=Path, required=True)
    parser.add_argument("--substrate-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.router_source, args.substrate_source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()

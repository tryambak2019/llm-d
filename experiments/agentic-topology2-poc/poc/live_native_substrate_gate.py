"""Run the proven Substrate causal gate against a live Responses endpoint."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .native_inference import NativeResponsesInference
from .substrate_causal_gate import run

EXPERIMENT_ROOT = Path(__file__).parents[1]
LIVE_CONTRACT = json.loads(
    (EXPERIMENT_ROOT / "modal-config.json").read_text(encoding="utf-8")
)


@dataclass(frozen=True)
class LiveConfiguration:
    base_url: str
    model: str
    headers: dict[str, str] = field(repr=False)
    max_output_tokens: int
    timeout_seconds: float
    enable_thinking: bool
    temperature: float
    top_p: float
    top_k: int
    seed: int


def validate_preflight_report(report: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if report.get("stage") != "native-responses-zero-gpu-capability-preflight":
        errors.append("wrong preflight stage")
    if report.get("status") != "passed" or report.get("errors"):
        errors.append("zero-GPU capability preflight did not pass")
    if report.get("gpu_allocated") is not False:
        errors.append("preflight does not attest zero GPU allocation")
    if report.get("network_requests_made") is not False:
        errors.append("preflight performed or omitted network-request attestation")
    expected = report.get("expected") or {}
    for name in ("model", "model_revision", "runtime_image"):
        if expected.get(name) != LIVE_CONTRACT[name]:
            errors.append(f"preflight {name} does not match the live contract")
    if expected.get("native_responses") != LIVE_CONTRACT["native_responses"]:
        errors.append("preflight native_responses does not match the live contract")
    return errors


def load_live_configuration(
    environ: Mapping[str, str], preflight_report: dict[str, Any]
) -> LiveConfiguration:
    errors = validate_preflight_report(preflight_report)
    endpoint = environ.get("TOPOLOGY2_RESPONSES_BASE_URL", "")
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path.rstrip("/")
    ):
        errors.append(
            "TOPOLOGY2_RESPONSES_BASE_URL must be an HTTPS origin without "
            "credentials, path, query, or fragment"
        )
    model = environ.get("TOPOLOGY2_INFERENCE_MODEL", "")
    if model != LIVE_CONTRACT["model"]:
        errors.append("TOPOLOGY2_INFERENCE_MODEL must match the pinned model")
    modal_key = environ.get("MODAL_KEY", "")
    modal_secret = environ.get("MODAL_SECRET", "")
    if not modal_key or not modal_secret:
        errors.append("MODAL_KEY and MODAL_SECRET are both required")
    if errors:
        raise ValueError("; ".join(errors))
    native = LIVE_CONTRACT["native_responses"]
    base_url = urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
    return LiveConfiguration(
        base_url=base_url,
        model=model,
        headers={"Modal-Key": modal_key, "Modal-Secret": modal_secret},
        max_output_tokens=int(native["max_output_tokens"]),
        timeout_seconds=float(LIVE_CONTRACT["inference_timeout_seconds"]),
        enable_thinking=bool(native["enable_thinking"]),
        temperature=float(native["temperature"]),
        top_p=float(native["top_p"]),
        top_k=int(native["top_k"]),
        seed=int(native["seed"]),
    )


def sanitize_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    """Remove live model text from the maintainer-facing JSON report."""
    sanitized = json.loads(json.dumps(evidence))
    for result in sanitized.get("results", []):
        output = result.pop("continuation_output", None)
        if isinstance(output, str):
            result["continuation_output_evidence"] = {
                "sha256": hashlib.sha256(output.encode("utf-8")).hexdigest(),
                "utf8_bytes": len(output.encode("utf-8")),
            }
    sanitized["live_endpoint"] = {
        "authenticated": True,
        "address_recorded": False,
        "credentials_recorded": False,
    }
    sanitized["prompt_or_response_text_recorded_in_report"] = False
    return sanitized


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight-report", type=Path, required=True)
    parser.add_argument("--actors", type=int, default=5)
    parser.add_argument("--actor-prefix", default="topology2-agent")
    parser.add_argument("--atespace", default="llm-d-agentic-topology2")
    parser.add_argument("--ate-cli", required=True)
    parser.add_argument("--substrate-source", type=Path, required=True)
    parser.add_argument("--kube-context", default="kind-llmd-agentic-poc")
    parser.add_argument("--actor-port-base", type=int, default=8600)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("artifacts/live-native-substrate")
    )
    args = parser.parse_args()
    preflight_report = json.loads(args.preflight_report.read_text(encoding="utf-8"))
    configuration = load_live_configuration(os.environ, preflight_report)
    inference = NativeResponsesInference(
        configuration.base_url,
        configuration.model,
        headers=configuration.headers,
        timeout=configuration.timeout_seconds,
        max_output_tokens=configuration.max_output_tokens,
        enable_thinking=configuration.enable_thinking,
        temperature=configuration.temperature,
        top_p=configuration.top_p,
        top_k=configuration.top_k,
        seed=configuration.seed,
    )
    evidence = run(
        args.output_dir,
        actors=args.actors,
        actor_prefix=args.actor_prefix,
        atespace=args.atespace,
        ate_cli=args.ate_cli,
        substrate_source=args.substrate_source,
        context=args.kube_context,
        actor_port_base=args.actor_port_base,
        inference=inference,
        record_response_text=False,
        stage="live-native-responses-real-substrate-causal-gate",
        scope=(
            "pinned live model native Responses call -> strict validation -> real "
            "Agent Substrate actor -> durable result -> previous_response_id "
            "continuation; one bounded authorized lifecycle"
        ),
    )
    sanitized = sanitize_evidence(evidence)
    report_path = args.output_dir / "substrate-causal-gate.json"
    report_path.write_text(json.dumps(sanitized, indent=2, sort_keys=True) + "\n")
    print(json.dumps(sanitized, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

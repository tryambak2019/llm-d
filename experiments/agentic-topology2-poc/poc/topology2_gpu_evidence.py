"""Allowlisted, checksummed publication for Topology-2 GPU evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any


CREDENTIAL_PATTERNS = (
    ("modal-secret", re.compile(r"\bws-[A-Za-z0-9_-]{8,}\b")),
    ("modal-key", re.compile(r"\bwk-[A-Za-z0-9_-]{8,}\b")),
    ("bearer", re.compile(r"(?i)authorization\s*[:=]\s*bearer\s+\S+")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")),
)
SENSITIVE_KEYS = re.compile(
    r"(authorization|credential|secret|token|private_key|endpoint|web_url|prompt|response_text)$",
    re.IGNORECASE,
)
IDENTITY_KEYS = re.compile(
    r"(^|_)(app_id|function_id|container_id|task_id|workspace_id|gpu_uuid|request_id)$",
    re.IGNORECASE,
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _redact(value: Any, key: str = "") -> Any:
    if SENSITIVE_KEYS.search(key):
        return value if isinstance(value, bool) else "[REDACTED]"
    if IDENTITY_KEYS.search(key) and isinstance(value, str):
        return {"sha256": _hash(value)}
    if isinstance(value, dict):
        return {name: _redact(child, name) for name, child in value.items()}
    if isinstance(value, list):
        return [_redact(child, key) for child in value]
    if isinstance(value, str):
        for _, pattern in CREDENTIAL_PATTERNS:
            value = pattern.sub("[REDACTED]", value)
    return value


def build_bundle(source: Path, destination: Path, allowlist: list[str]) -> dict[str, Any]:
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError("publication destination must be empty")
    destination.mkdir(parents=True, mode=0o700, exist_ok=True)
    copied: list[dict[str, Any]] = []
    missing: list[str] = []
    findings: list[dict[str, str]] = []
    for relative in allowlist:
        path = source / relative
        if not path.is_file():
            missing.append(relative)
            continue
        value = json.loads(path.read_text(encoding="utf-8"))
        target = destination / relative
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        target.write_text(json.dumps(_redact(value), indent=2, sort_keys=True) + "\n")
        target.chmod(0o600)
        text = target.read_text(encoding="utf-8")
        for name, pattern in CREDENTIAL_PATTERNS:
            if pattern.search(text):
                findings.append({"path": relative, "category": name})
        copied.append(
            {
                "path": relative,
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                "bytes": target.stat().st_size,
            }
        )
    required = {"authorization-report.json", "cleanup-report.json", "rca-report.json"}
    required_missing = sorted(required.intersection(missing))
    report = {
        "schema_version": 1,
        "stage": "topology2-gpu-publishable-evidence",
        "status": "passed" if not findings and not required_missing else "failed",
        "copied_files": copied,
        "missing_allowlisted_files": missing,
        "required_missing": required_missing,
        "findings": findings,
        "raw_logs_published": False,
        "recursive_copy_used": False,
        "credentials_recorded": False if not findings else "unknown",
    }
    manifest = destination / "MANIFEST.json"
    manifest.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    manifest.chmod(0o600)
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    result = build_bundle(
        args.source, args.destination, list(config["security"]["publish_allowlist"])
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()

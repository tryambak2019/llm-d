"""Create a conservative, checksummed maintainer-facing evidence bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any


LOCAL_ONLY_SUFFIXES = (".log", ".err", ".local.json")
SENSITIVE_KEYS = re.compile(
    r"(authorization|credential|modal[_-]?(key|secret)|token_secret|private[_-]?key|"
    r"endpoint|web_url|prompt|response_text|continuation_output)$",
    re.IGNORECASE,
)
CREDENTIAL_PATTERNS = (
    ("modal-secret", re.compile(r"\bws-[A-Za-z0-9_-]{8,}\b")),
    ("bearer", re.compile(r"(?i)authorization\s*[:=]\s*bearer\s+\S+")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")),
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _redact(value: Any, key: str = "") -> Any:
    if SENSITIVE_KEYS.search(key):
        if isinstance(value, bool):
            return value
        return "[REDACTED]"
    if isinstance(value, dict):
        return {name: _redact(child, name) for name, child in value.items()}
    if isinstance(value, list):
        return [_redact(child, key) for child in value]
    if isinstance(value, str):
        redacted = value
        for _, pattern in CREDENTIAL_PATTERNS:
            redacted = pattern.sub("[REDACTED]", redacted)
        return redacted
    return value


def _structured_copy(source: Path, destination: Path) -> bool:
    try:
        if source.suffix == ".json":
            value = json.loads(source.read_text(encoding="utf-8"))
            destination.write_text(
                json.dumps(_redact(value), indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            return True
        if source.suffix == ".jsonl":
            rows = [
                json.dumps(_redact(json.loads(line)), sort_keys=True)
                for line in source.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            destination.write_text("\n".join(rows) + ("\n" if rows else ""))
            return True
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    return False


def build_bundle(source: Path, destination: Path) -> dict[str, Any]:
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError(
            f"refusing to mix evidence with non-empty destination: {destination}"
        )
    destination.mkdir(parents=True, exist_ok=True)
    copied: list[dict[str, Any]] = []
    local_only: list[dict[str, Any]] = []
    for path in sorted(source.rglob("*")):
        if not path.is_file() or destination in path.parents:
            continue
        relative = path.relative_to(source)
        record = {"path": str(relative), "sha256": _sha256(path), "bytes": path.stat().st_size}
        if path.name.endswith(LOCAL_ONLY_SUFFIXES):
            local_only.append(record)
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if not _structured_copy(path, target):
            shutil.copyfile(path, target)
        copied.append({"path": str(relative), "sha256": _sha256(target), "bytes": target.stat().st_size})

    findings: list[dict[str, str]] = []
    for record in copied:
        path = destination / record["path"]
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for name, pattern in CREDENTIAL_PATTERNS:
            if pattern.search(text):
                findings.append({"path": record["path"], "category": name})
    report = {
        "schema_version": 1,
        "status": "passed" if not findings else "failed",
        "copied_files": copied,
        "local_only_files": local_only,
        "findings": findings,
        "raw_logs_published": False,
        "credentials_recorded": False if not findings else "unknown",
    }
    (destination / "MANIFEST.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    report = build_bundle(args.source, args.destination)
    print(json.dumps(report, indent=2, sort_keys=True))
    if report["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()

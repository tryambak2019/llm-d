"""Join fixed-rate reliability decisions with sampled vLLM and GPU metrics."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .performance_report import load_jsonl, phase_metrics


def build_report(output_dir: Path) -> dict[str, Any]:
    study = json.loads((output_dir / "reliability-study.json").read_text())
    requests = load_jsonl(output_dir / "request-results.jsonl")
    measured = [
        request for request in requests if request["scheduled_epoch"] is not None
    ]
    vllm_samples = load_jsonl(output_dir / "metrics" / "vllm-timeseries.jsonl")
    gpu_samples = load_jsonl(output_dir / "metrics" / "gpu-timeseries.jsonl")
    report = study | {
        "phase_metrics": phase_metrics(measured, vllm_samples, gpu_samples),
        "metric_sample_count": len(vllm_samples),
        "metric_samples_with_errors": sum(
            bool(sample["errors"]) for sample in vllm_samples
        ),
    }
    (output_dir / "reliability-report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(build_report(args.output_dir), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

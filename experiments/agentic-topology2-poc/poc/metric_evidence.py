"""Extract redacted EPP, vLLM, GPU, and memory samples from Modal logs."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any


def load_json_events(log_path: Path) -> list[dict[str, Any]]:
    records = []
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        marker = line.find("{")
        if marker < 0:
            continue
        try:
            record = json.loads(line[marker:])
        except json.JSONDecodeError:
            continue
        prefix = line[:marker].split()
        record["modal_function_id"] = next(
            (field for field in prefix if field.startswith("fu-")), None
        )
        record["modal_task_id"] = next(
            (field for field in prefix if field.startswith("ta-")), None
        )
        records.append(record)
    return records


def load_metric_samples(log_path: Path) -> list[dict[str, Any]]:
    return [
        record
        for record in load_json_events(log_path)
        if record.get("event") == "topology2_metric_sample"
    ]


def numeric_summary(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {
        "minimum": min(values),
        "maximum": max(values),
        "mean": statistics.fmean(values),
    }


def summarize(samples: list[dict[str, Any]]) -> dict[str, Any]:
    gpu_names = sorted(
        {name for sample in samples for name in (sample.get("gpu") or {})}
    )
    vllm_names = sorted(
        {name for sample in samples for name in (sample.get("vllm") or {})}
    )
    epp_names = sorted(
        {name for sample in samples for name in (sample.get("epp") or {})}
    )
    memory_names = sorted(
        {name for sample in samples for name in (sample.get("memory") or {})}
    )
    return {
        "schema_version": 1,
        "sample_count": len(samples),
        "samples_with_errors": sum(bool(sample.get("errors")) for sample in samples),
        "gpu": {
            name: numeric_summary(
                [
                    float(sample["gpu"][name])
                    for sample in samples
                    if name in (sample.get("gpu") or {})
                ]
            )
            for name in gpu_names
        },
        "vllm": {
            name: numeric_summary(
                [
                    float(sample["vllm"][name])
                    for sample in samples
                    if name in (sample.get("vllm") or {})
                ]
            )
            for name in vllm_names
        },
        "epp": {
            name: numeric_summary(
                [
                    float(sample["epp"][name])
                    for sample in samples
                    if name in (sample.get("epp") or {})
                ]
            )
            for name in epp_names
        },
        "memory": {
            name: numeric_summary(
                [
                    float(sample["memory"][name])
                    for sample in samples
                    if name in (sample.get("memory") or {})
                ]
            )
            for name in memory_names
        },
        "modal_function_ids": sorted(
            {
                sample["modal_function_id"]
                for sample in samples
                if sample.get("modal_function_id")
            }
        ),
        "modal_task_ids": sorted(
            {
                sample["modal_task_id"]
                for sample in samples
                if sample.get("modal_task_id")
            }
        ),
        "credentials_recorded": False,
        "response_text_recorded": False,
    }


def write_evidence(log_path: Path, output_dir: Path) -> dict[str, Any]:
    samples = load_metric_samples(log_path)
    if not samples:
        raise RuntimeError("Modal log contains no topology2_metric_sample records")
    output_dir.mkdir(parents=True, exist_ok=True)
    vllm_path = output_dir / "vllm-timeseries.jsonl"
    epp_path = output_dir / "epp-timeseries.jsonl"
    gpu_path = output_dir / "gpu-timeseries.jsonl"
    memory_path = output_dir / "memory-timeseries.jsonl"
    with (
        vllm_path.open("w", encoding="utf-8") as vllm_output,
        epp_path.open("w", encoding="utf-8") as epp_output,
        gpu_path.open("w", encoding="utf-8") as gpu_output,
        memory_path.open("w", encoding="utf-8") as memory_output,
    ):
        for sample in samples:
            common = {
                "schema_version": sample["schema_version"],
                "wall_time": sample["wall_time"],
                "monotonic_ns": sample["monotonic_ns"],
                "errors": sample.get("errors") or [],
                "modal_function_id": sample.get("modal_function_id"),
                "modal_task_id": sample.get("modal_task_id"),
            }
            vllm_output.write(
                json.dumps(
                    common | {"metrics": sample.get("vllm") or {}}, sort_keys=True
                )
                + "\n"
            )
            epp_output.write(
                json.dumps(
                    common | {"metrics": sample.get("epp") or {}}, sort_keys=True
                )
                + "\n"
            )
            gpu_output.write(
                json.dumps(
                    common | {"metrics": sample.get("gpu") or {}}, sort_keys=True
                )
                + "\n"
            )
            memory_output.write(
                json.dumps(
                    common | {"metrics": sample.get("memory") or {}}, sort_keys=True
                )
                + "\n"
            )
    evidence = summarize(samples)
    ready_events = [
        event
        for event in load_json_events(log_path)
        if event.get("event") == "topology1_endpoint_ready"
    ]
    evidence["endpoint_ready_events"] = ready_events
    (output_dir / "metric-summary.json").write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return evidence


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(write_evidence(args.log, args.output_dir), indent=2, sort_keys=True)
    )


if __name__ == "__main__":
    main()

"""Render dependency-free, sanitized SVGs for the Topology 2 review."""

from __future__ import annotations

import argparse
import hashlib
import json
from html import escape
from pathlib import Path
from typing import Any


COLORS = {
    "blue": "#2563eb",
    "green": "#15803d",
    "amber": "#d97706",
    "red": "#dc2626",
    "purple": "#7c3aed",
    "cyan": "#0891b2",
}
STYLE = """
:root{--bg:#fff;--fg:#172033;--muted:#596579;--grid:#d9dee8;--track:#edf0f5}
@media(prefers-color-scheme:dark){:root{--bg:#0d1117;--fg:#e6edf3;--muted:#9da7b5;--grid:#30363d;--track:#21262d}}
text{font-family:system-ui,-apple-system,sans-serif;fill:var(--fg)}
.title{font-size:22px;font-weight:650}.subtitle{font-size:14px;fill:var(--muted)}
.heading{font-size:14px;font-weight:650}.label{font-size:14px}.small{font-size:12px;fill:var(--muted)}
.value{font-size:13px;font-weight:650}.inverse{fill:#fff}.grid{stroke:var(--grid);stroke-width:1}
.axis{stroke:var(--muted);stroke-width:1.25}.track{fill:var(--track)}
""".strip()


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TypeError(f"expected JSON object: {path}")
    return value


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def start_svg(width: int, height: int, title: str, description: str) -> list[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
        f'<title id="title">{escape(title)}</title>',
        f'<desc id="description">{escape(description)}</desc>',
        '<rect width="100%" height="100%" fill="var(--bg)"/>',
        f"<style>{STYLE}</style>",
        f'<text class="title" x="{width / 2}" y="34" text-anchor="middle">{escape(title)}</text>',
    ]


def write_svg(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join([*lines, "</svg>"]) + "\n", encoding="utf-8")


def render_protocol_coverage(contract: dict[str, Any], output: Path) -> None:
    requirements = contract["requirements"]
    width, height = 1120, 680
    left, top, row_height = 42, 116, 52
    lines = start_svg(
        width,
        height,
        "Topology 2 protocol contract coverage",
        "Matrix of authenticated identity, transport, and seven signal contracts. Bounded integrated evidence verifies Router-to-Substrate transport and signals one through four; the identity root and reverse-direction signals remain incomplete.",
    )
    lines.extend(
        [
            '<text class="subtitle" x="560" y="59" text-anchor="middle">Verified = demonstrated end to end in the bounded scope; partial and missing contracts remain outside it.</text>',
            '<text class="heading" x="42" y="94">Contract</text>',
            '<text class="heading" x="446" y="94">Publisher / owner</text>',
            '<text class="heading" x="650" y="94">Required effect</text>',
            '<text class="heading" x="1018" y="94" text-anchor="middle">Status</text>',
        ]
    )
    counts = {"verified": 0, "partial": 0, "missing": 0}
    status_colors = {
        "verified": COLORS["green"],
        "partial": COLORS["amber"],
        "missing": COLORS["red"],
    }
    for index, requirement in enumerate(requirements):
        status = requirement["status"]
        counts[status] += 1
        y = top + index * row_height
        lines.extend(
            [
                f'<line class="grid" x1="{left}" y1="{y - 18}" x2="1078" y2="{y - 18}"/>',
                f'<text class="small" x="{left}" y="{y + 1}">{escape(requirement["id"])}</text>',
                f'<text class="label" x="120" y="{y + 1}">{escape(requirement["name"])}</text>',
                f'<text class="label" x="446" y="{y + 1}">{escape(requirement["owner"])}</text>',
                f'<text class="label" x="650" y="{y + 1}">{escape(requirement["effect"])}</text>',
                f'<rect x="974" y="{y - 16}" width="88" height="27" rx="13" fill="{status_colors[status]}" opacity="0.16"/>',
                f'<text class="value" x="1018" y="{y + 2}" text-anchor="middle" fill="{status_colors[status]}">{status.upper()}</text>',
            ]
        )
    footer_y = top + len(requirements) * row_height + 10
    lines.extend(
        [
            f'<line class="grid" x1="{left}" y1="{footer_y - 24}" x2="1078" y2="{footer_y - 24}"/>',
            f'<text class="heading" x="{left}" y="{footer_y + 5}">Decision:</text>',
            f'<text class="label" x="112" y="{footer_y + 5}">signals 1–4 are verified in the bounded direction; identity root and reverse signals remain incomplete.</text>',
            f'<text class="small" x="1078" y="{footer_y + 5}" text-anchor="end">{counts["verified"]} verified · {counts["partial"]} partial · {counts["missing"]} missing</text>',
        ]
    )
    write_svg(output, lines)


def render_live_accounting(native: dict[str, Any], output: Path) -> None:
    workload = native["live_workload"]
    lifecycle = workload["lifecycle"]
    worker = float(lifecycle["actor_worker_seconds"])
    overhead = float(lifecycle["lifecycle_overhead_seconds"])
    total = worker + overhead
    width, height = 1040, 500
    left, bar_y, bar_width, bar_height = 70, 140, 900, 64
    worker_width = bar_width * worker / total
    lines = start_svg(
        width,
        height,
        "Bounded live mechanism accounting",
        "One live five-actor lifecycle used 5.061 seconds of actor worker time and 8.753 seconds of lifecycle overhead, with six attempts, five operations, five effects, one duplicate replay, and one restart recovery.",
    )
    lines.extend(
        [
            '<text class="subtitle" x="520" y="59" text-anchor="middle">One bounded lifecycle; descriptive accounting, not a latency benchmark.</text>',
            f'<rect class="track" x="{left}" y="{bar_y}" width="{bar_width}" height="{bar_height}" rx="4"/>',
            f'<rect x="{left}" y="{bar_y}" width="{worker_width:.2f}" height="{bar_height}" rx="4" fill="{COLORS["blue"]}"/>',
            f'<rect x="{left + worker_width:.2f}" y="{bar_y}" width="{bar_width - worker_width:.2f}" height="{bar_height}" rx="4" fill="{COLORS["purple"]}"/>',
            f'<text class="value inverse" x="{left + worker_width / 2:.2f}" y="{bar_y + 37}" text-anchor="middle">Actor worker {worker:.3f}s</text>',
            f'<text class="value inverse" x="{left + worker_width + (bar_width - worker_width) / 2:.2f}" y="{bar_y + 37}" text-anchor="middle">Lifecycle overhead {overhead:.3f}s</text>',
            f'<text class="small" x="{left}" y="{bar_y + 88}">Accounted lifecycle time: {total:.3f}s</text>',
        ]
    )
    metrics = [
        ("Attempts", workload["attempt_count"]),
        ("Operations", workload["operation_count"]),
        ("Durable effects", workload["effect_count"]),
        ("Committed replay", workload["duplicate_replay_count"]),
        ("Restart recovery", workload["restart_recovery_count"]),
    ]
    box_y, box_width, gap = 285, 158, 25
    start_x = (width - (len(metrics) * box_width + (len(metrics) - 1) * gap)) / 2
    for index, (label, value) in enumerate(metrics):
        x = start_x + index * (box_width + gap)
        lines.extend(
            [
                f'<rect class="track" x="{x:.2f}" y="{box_y}" width="{box_width}" height="90" rx="5"/>',
                f'<text class="title" x="{x + box_width / 2:.2f}" y="{box_y + 39}" text-anchor="middle">{value}</text>',
                f'<text class="small" x="{x + box_width / 2:.2f}" y="{box_y + 66}" text-anchor="middle">{escape(label)}</text>',
            ]
        )
    lines.extend(
        [
            '<text class="heading" x="70" y="445">Decision:</text>',
            '<text class="label" x="140" y="445">causal and recovery contracts work; repeat integrated runs before optimizing overhead.</text>',
        ]
    )
    write_svg(output, lines)


def render_kv_retention(
    lifecycle_1: dict[str, Any], lifecycle_2: dict[str, Any], output: Path
) -> None:
    series = [
        ("Lifecycle 1 · forward", lifecycle_1["capacity"]["replays"], COLORS["blue"]),
        ("Lifecycle 2 · reverse", lifecycle_2["capacity"]["replays"], COLORS["cyan"]),
    ]
    width, height = 1040, 600
    left, right, top, bottom = 90, 45, 110, 120
    plot_width, plot_height = width - left - right, height - top - bottom
    y_max = 0.60
    lines = start_svg(
        width,
        height,
        "CPU KV retention replay TTFT",
        "Grouped bars compare four replay time-to-first-token measurements in two independent lifecycles. Every replay restored exactly 8,128 external-hit tokens and 932,184,064 bytes.",
    )
    lines.extend(
        [
            '<text class="subtitle" x="520" y="59" text-anchor="middle">8/8 complete replays; negative control: zero hits and zero load bytes.</text>',
            f'<text class="label" x="24" y="{top + plot_height / 2}" text-anchor="middle" transform="rotate(-90 24 {top + plot_height / 2})">TTFT (seconds)</text>',
        ]
    )
    for tick in range(7):
        value = tick / 10
        y = top + plot_height - plot_height * value / y_max
        lines.extend(
            [
                f'<line class="grid" x1="{left}" y1="{y:.2f}" x2="{left + plot_width}" y2="{y:.2f}"/>',
                f'<text class="small" x="{left - 12}" y="{y + 4:.2f}" text-anchor="end">{value:.1f}</text>',
            ]
        )
    group_width = plot_width / 4
    bar_width = 66
    for replay_index in range(4):
        center = left + group_width * (replay_index + 0.5)
        lines.append(
            f'<text class="label" x="{center:.2f}" y="{top + plot_height + 30}" text-anchor="middle">Execution {replay_index + 1}</text>'
        )
        for series_index, (_, replays, color) in enumerate(series):
            value = float(replays[replay_index]["ttft_seconds"])
            height_value = plot_height * value / y_max
            x = center + (series_index - 0.5) * bar_width - bar_width / 2
            y = top + plot_height - height_value
            lines.extend(
                [
                    f'<rect x="{x:.2f}" y="{y:.2f}" width="{bar_width}" height="{height_value:.2f}" rx="3" fill="{color}"/>',
                    f'<text class="value" x="{x + bar_width / 2:.2f}" y="{y - 7:.2f}" text-anchor="middle">{value:.3f}</text>',
                ]
            )
    legend_y = 82
    for index, (label, _, color) in enumerate(series):
        x = 300 + index * 265
        lines.extend(
            [
                f'<rect x="{x}" y="{legend_y - 13}" width="16" height="16" rx="2" fill="{color}"/>',
                f'<text class="label" x="{x + 24}" y="{legend_y}">{escape(label)}</text>',
            ]
        )
    lines.extend(
        [
            '<text class="small" x="90" y="535">Exact result per replay: 8,128 external-hit tokens · 932,184,064 load bytes</text>',
            '<text class="heading" x="90" y="570">Decision:</text>',
            '<text class="label" x="160" y="570">bounded retention is feasible; session-directed demote/prefetch remains unproven.</text>',
        ]
    )
    write_svg(output, lines)


def render_budget_utilization(
    native: dict[str, Any],
    aggregate: dict[str, Any],
    kv_config: dict[str, Any],
    output: Path,
) -> None:
    cost = kv_config["cost"]
    native_cost = native["cost"]
    rows = [
        (
            "Native GPU time",
            native_cost["gpu_upper_bound_seconds"],
            600,
            "seconds",
        ),
        (
            "Native L4 cost",
            native_cost["estimated_l4_usd"],
            native_cost["maximum_l4_usd"],
            "USD",
        ),
        (
            "KV aggregate GPU time",
            aggregate["aggregate_gpu_upper_bound_seconds"],
            cost["maximum_aggregate_gpu_seconds"],
            "seconds",
        ),
        (
            "KV aggregate L4 cost",
            aggregate["estimated_aggregate_gpu_cost_usd"],
            cost["maximum_aggregate_gpu_usd"],
            "USD",
        ),
        (
            "KV aggregate non-CPU cost",
            aggregate["estimated_aggregate_modal_cost_excluding_cpu_usd"],
            aggregate["estimated_aggregate_modal_cost_excluding_cpu_usd"]
            + aggregate["aggregate_modal_cpu_cost_headroom_usd"],
            "USD",
        ),
    ]
    width, height = 1040, 600
    left, top, bar_width, row_height = 285, 120, 640, 76
    lines = start_svg(
        width,
        height,
        "Bounded run budget utilization",
        "Five horizontal bars compare measured upper bounds or estimated costs with their predeclared caps. Every value uses less than half of its cap.",
    )
    lines.append(
        '<text class="subtitle" x="520" y="59" text-anchor="middle">Safety ceilings, not production targets; KV estimate excludes CPU billing.</text>'
    )
    for index, (label, actual, cap, unit) in enumerate(rows):
        percent = float(actual) / float(cap) * 100
        y = top + index * row_height
        actual_text = (
            f"${actual:.3f} / ${cap:.3f}"
            if unit == "USD"
            else f"{int(actual)}s / {int(cap)}s"
        )
        lines.extend(
            [
                f'<text class="label" x="{left - 18}" y="{y + 25}" text-anchor="end">{escape(label)}</text>',
                f'<rect class="track" x="{left}" y="{y}" width="{bar_width}" height="38" rx="4"/>',
                f'<rect x="{left}" y="{y}" width="{bar_width * percent / 100:.2f}" height="38" rx="4" fill="{COLORS["green"]}"/>',
                f'<text class="value inverse" x="{left + 12}" y="{y + 25}">{percent:.1f}%</text>',
                f'<text class="small" x="{left + bar_width + 15}" y="{y + 25}">{actual_text}</text>',
            ]
        )
    lines.extend(
        [
            '<text class="heading" x="70" y="555">Decision:</text>',
            '<text class="label" x="140" y="555">the bounded experiments fit their safety budgets; these ceilings do not establish production economics.</text>',
        ]
    )
    write_svg(output, lines)


def render_all(
    contract_path: Path,
    native_path: Path,
    lifecycle_1_path: Path,
    lifecycle_2_path: Path,
    aggregate_path: Path,
    kv_config_path: Path,
    output_dir: Path,
) -> None:
    inputs = {
        "contract": contract_path,
        "native": native_path,
        "kv_lifecycle_1": lifecycle_1_path,
        "kv_lifecycle_2": lifecycle_2_path,
        "kv_aggregate": aggregate_path,
        "kv_config": kv_config_path,
    }
    values = {name: read_json(path) for name, path in inputs.items()}
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        "protocol-contract-coverage.svg": lambda path: render_protocol_coverage(
            values["contract"], path
        ),
        "live-mechanism-accounting.svg": lambda path: render_live_accounting(
            values["native"], path
        ),
        "kv-retention-feasibility.svg": lambda path: render_kv_retention(
            values["kv_lifecycle_1"], values["kv_lifecycle_2"], path
        ),
        "bounded-budget-utilization.svg": lambda path: render_budget_utilization(
            values["native"], values["kv_aggregate"], values["kv_config"], path
        ),
    }
    for filename, renderer in outputs.items():
        renderer(output_dir / filename)
    manifest = {
        "schema_version": 1,
        "generator": "poc.plot_topology2_review",
        "inputs": {name: sha256(path) for name, path in inputs.items()},
        "outputs": {
            filename: sha256(output_dir / filename) for filename in outputs
        },
    }
    (output_dir / "MANIFEST.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--native-report", type=Path, required=True)
    parser.add_argument("--kv-lifecycle-1", type=Path, required=True)
    parser.add_argument("--kv-lifecycle-2", type=Path, required=True)
    parser.add_argument("--kv-aggregate", type=Path, required=True)
    parser.add_argument("--kv-config", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    render_all(
        args.contract,
        args.native_report,
        args.kv_lifecycle_1,
        args.kv_lifecycle_2,
        args.kv_aggregate,
        args.kv_config,
        args.output_dir,
    )


if __name__ == "__main__":
    main()

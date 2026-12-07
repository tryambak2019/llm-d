"""Render dependency-free SVG charts from a comparison CSV."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path


COLORS = {"completion-wake": "#2563eb", "always-on": "#f97316"}
LABELS = {"completion-wake": "Wake on completion", "always-on": "Always-on"}


def render_grouped_bars(
    rows: list[dict[str, str]], metric: str, y_label: str, title: str, output: Path
) -> None:
    width, height = 900, 520
    left, right, top, bottom = 100, 35, 75, 85
    plot_w, plot_h = width - left - right, height - top - bottom
    repetitions = sorted({int(row["repetition"]) for row in rows})
    values = [float(row[metric]) for row in rows]
    y_max = max(values) * 1.18
    tick_count = 5
    group_w = plot_w / len(repetitions)
    bar_w = min(72, group_w * 0.28)

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<style>text{font-family:system-ui,-apple-system,sans-serif;fill:#172033}.grid{stroke:#d9dee8;stroke-width:1}.axis{stroke:#465166;stroke-width:1.5}.value{font-size:12px}.tick{font-size:13px}.label{font-size:15px}.title{font-size:20px;font-weight:650}.legend{font-size:14px}</style>',
        f'<text class="title" x="{width / 2}" y="32" text-anchor="middle">{title}</text>',
        f'<text class="label" x="24" y="{top + plot_h / 2}" text-anchor="middle" transform="rotate(-90 24 {top + plot_h / 2})">{y_label}</text>',
        f'<text class="label" x="{left + plot_w / 2}" y="{height - 24}" text-anchor="middle">Test number</text>',
    ]
    for tick in range(tick_count + 1):
        value = y_max * tick / tick_count
        y = top + plot_h - plot_h * tick / tick_count
        svg.extend(
            [
                f'<line class="grid" x1="{left}" y1="{y:.2f}" x2="{left + plot_w}" y2="{y:.2f}"/>',
                f'<text class="tick" x="{left - 10}" y="{y + 4:.2f}" text-anchor="end">{value:.1f}</text>',
            ]
        )
    svg.extend(
        [
            f'<line class="axis" x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_h}"/>',
            f'<line class="axis" x1="{left}" y1="{top + plot_h}" x2="{left + plot_w}" y2="{top + plot_h}"/>',
        ]
    )

    indexed = {(int(row["repetition"]), row["arm"]): row for row in rows}
    for group_index, repetition in enumerate(repetitions):
        center = left + group_w * (group_index + 0.5)
        svg.append(
            f'<text class="tick" x="{center:.2f}" y="{top + plot_h + 25}" text-anchor="middle">{repetition}</text>'
        )
        for arm_index, arm in enumerate(("completion-wake", "always-on")):
            value = float(indexed[(repetition, arm)][metric])
            bar_h = plot_h * value / y_max
            x = center + (arm_index - 0.5) * bar_w - bar_w / 2
            y = top + plot_h - bar_h
            svg.extend(
                [
                    f'<rect x="{x:.2f}" y="{y:.2f}" width="{bar_w:.2f}" height="{bar_h:.2f}" fill="{COLORS[arm]}" rx="2"/>',
                    f'<text class="value" x="{x + bar_w / 2:.2f}" y="{y - 7:.2f}" text-anchor="middle">{value:.2f}</text>',
                ]
            )

    legend_x = width - 330
    for index, arm in enumerate(("completion-wake", "always-on")):
        x = legend_x + index * 165
        svg.extend(
            [
                f'<rect x="{x}" y="48" width="16" height="16" fill="{COLORS[arm]}" rx="2"/>',
                f'<text class="legend" x="{x + 23}" y="61">{LABELS[arm]}</text>',
            ]
        )
    svg.append("</svg>")
    output.write_text("\n".join(svg) + "\n")


def render_real_inference_placeholder(output: Path) -> None:
    width, height = 900, 520
    left, right, top, bottom = 100, 35, 75, 85
    plot_w, plot_h = width - left - right, height - top - bottom
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<style>text{font-family:system-ui,-apple-system,sans-serif;fill:#172033}.grid{stroke:#d9dee8;stroke-width:1}.axis{stroke:#465166;stroke-width:1.5}.tick{font-size:13px}.label{font-size:15px}.title{font-size:20px;font-weight:650}.legend{font-size:14px}.empty{font-size:23px;font-weight:650;fill:#596579}.required{font-size:15px;fill:#707b8d}</style>',
        f'<text class="title" x="{width / 2}" y="32" text-anchor="middle">End-to-end completion time with real inference</text>',
        f'<text class="label" x="24" y="{top + plot_h / 2}" text-anchor="middle" transform="rotate(-90 24 {top + plot_h / 2})">Completion time (seconds)</text>',
        f'<text class="label" x="{left + plot_w / 2}" y="{height - 24}" text-anchor="middle">Test number</text>',
    ]
    for tick in range(1, 6):
        y = top + plot_h * tick / 6
        svg.append(
            f'<line class="grid" x1="{left}" y1="{y:.2f}" x2="{left + plot_w}" y2="{y:.2f}"/>'
        )
    svg.extend(
        [
            f'<line class="axis" x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_h}"/>',
            f'<line class="axis" x1="{left}" y1="{top + plot_h}" x2="{left + plot_w}" y2="{top + plot_h}"/>',
        ]
    )
    for index in range(1, 4):
        x = left + plot_w * (index - 0.5) / 3
        svg.append(
            f'<text class="tick" x="{x:.2f}" y="{top + plot_h + 25}" text-anchor="middle">{index}</text>'
        )
    svg.extend(
        [
            f'<text class="empty" x="{left + plot_w / 2}" y="{top + plot_h / 2 - 8}" text-anchor="middle">No data yet</text>',
            f'<text class="required" x="{left + plot_w / 2}" y="{top + plot_h / 2 + 22}" text-anchor="middle">GPU or TPU required</text>',
        ]
    )
    legend_x = width - 330
    for index, arm in enumerate(("completion-wake", "always-on")):
        x = legend_x + index * 165
        svg.extend(
            [
                f'<rect x="{x}" y="48" width="16" height="16" fill="{COLORS[arm]}" rx="2"/>',
                f'<text class="legend" x="{x + 23}" y="61">{LABELS[arm]}</text>',
            ]
        )
    svg.append("</svg>")
    output.write_text("\n".join(svg) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--comparison", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    with args.comparison.open() as source:
        rows = list(csv.DictReader(source))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    render_grouped_bars(
        rows,
        "actor_worker_seconds",
        "Total actor running time (seconds)",
        "Total actor running time by lifecycle policy",
        args.output_dir / "actor-worker-seconds.svg",
    )
    render_grouped_bars(
        rows,
        "application_latency_seconds",
        "End-to-end completion time (seconds)",
        "End-to-end completion time",
        args.output_dir / "application-latency.svg",
    )
    render_real_inference_placeholder(args.output_dir / "real-inference-placeholder.svg")


if __name__ == "__main__":
    main()

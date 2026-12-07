# Five-actor lifecycle PoC review

This page collects the measured plots and interpretation for quick review.

## Headline result

Across three paired five-actor repetitions with a deterministic two-second
mock inference wait:

- Completion-wake kept the five actors running for **1.755 total seconds on
  average**, versus **11.250 seconds** for always-on: an observed **84.4%
  reduction in total actor running time**.
- Mean application latency was **2.505 seconds**, versus **2.318 seconds** for
  always-on: an observed **0.186-second increase**.
- All six trials passed lifecycle-telemetry completeness checks, and all 30
  turns completed exactly once.

## Total actor running time

![Grouped bar chart comparing completion-wake and always-on total actor running time over three paired repetitions.](artifacts/five-actor/actor-worker-seconds.svg)

The y-axis is the sum of time spent in Substrate's committed `running` state
across all five actors. Time in `resuming` and `suspending` is not counted.
This measures actor lifecycle state, not continuous CPU utilization.

## End-to-end application latency

![Grouped bar chart comparing completion-wake and always-on application latency over three paired repetitions.](artifacts/five-actor/application-latency.svg)

Application latency covers submission through application-level completion.
Completion-wake performs an additional suspend/resume cycle, which explains
the observed latency tradeoff.

## Evidence boundary

These are measured Agent Substrate lifecycle results with a deterministic mock
inference service. They demonstrate lifecycle behavior, not LLM throughput,
GPU/TPU utilization, HBM or KV-cache savings, or production cost.

For the complete method and per-trial table, see [RESULTS.md](RESULTS.md).
Machine-readable evidence is in
[`artifacts/five-actor/`](artifacts/five-actor/).

# Agent lifecycle PoC validation record

Date: 2026-12-06 (America/Toronto)

This record covers one completion-wake run and one always-on control run on a
local Apple Silicon Docker Desktop kind cluster. It is control-plane evidence,
not an LLM or GPU performance result.

## Environment

- llm-d base commit: `1868b6a5`
- Agent Substrate base commit: `90c70ed99`
- Cluster: `kind-llmd-agentic-poc`
- Sandbox: gVisor, ARM64
- Actor image:
  `localhost:5001/agentic-lifecycle-poc@sha256:42a0551dc9fe128522d35873cad9d956824608be21397fcde977952d0204bcbd`
- Worker image:
  `localhost:5001/ateworker-gvisor@sha256:bdb929214c48684e29d3ae676f7df787b3a0dd57a0110bd2fad22170309757bc`
- Mock completion delay: 5 seconds

## Completion-wake observation

Request ID: `7959f743-67a4-437e-98e0-bc835a81c586`

Observed UTC timestamps:

| Event | Timestamp |
| --- | --- |
| Actor submitted request | `02:36:16.353` |
| Actor checkpoint started | `02:36:16.418` |
| Actor checkpoint finished | `02:36:16.471` |
| Broker committed result | `02:36:21.384` |
| Actor restore started | `02:36:21.432` |
| Actor restored | `02:36:21.495` |
| Actor received notification | `02:36:21.535` |
| Actor retrieved result | `02:36:21.556` |
| Actor completed turn | `02:36:21.556` |
| Actor received duplicate notification | `02:36:21.632` |

For this single run, result commit to actor restore start was about 48 ms,
commit to restored was about 110 ms, and commit to turn completion was about
172 ms. These values describe one local run and are not benchmark percentiles.

The actor state showed a completed memory-fidelity snapshot and a new running
worker assignment after completion ingress. The actor emitted one
`turn_completed` event and stored `completion_count: 1` after two completion
notifications.

## Always-on control

Request ID: `d0f7f786-501e-4c73-b8f9-f8e066a426c0`

The same actor completed another turn with the same five-second mock delay
without suspension. It also stored one completion after two notifications.
This establishes that both experiment arms execute, but it is not yet a valid
actor-worker-seconds comparison.

After the runs, `agent-1` was explicitly returned to
`ACTOR_STATE_SUSPENDED`. The cluster was left running for repeatability.

## Repeated five-actor paired comparison

The follow-up run used a versioned actor template and image so the one-actor
evidence above remained intact:

- Actor template: `agentic-lifecycle-poc-v2`
- Actor image:
  `localhost:5001/agentic-lifecycle-poc@sha256:098875dd66565567d44a755ce57e959a1b9eca7a48bfa4c42509662fc277ed70`
- Actors: `trial-agent-1` through `trial-agent-5`
- Dedicated ready workers: 5
- Mock completion delay: 2 seconds
- Paired repetitions: 3; arm order alternated
- Completed turns: 30 of 30, each applied once

Each trial began and ended with all five actors synchronously suspended. The
parser read committed `ate.actor.state_changed` JSON records from both current
Substrate API-server replicas. It defines total actor running time as the time
from a `running` transition to the next non-running transition, summed across
the five actors. Time in
`resuming` and `suspending` is reported separately rather than folded into
running time. A trial is invalid if an actor lacks lifecycle records, never
reaches running, or does not end suspended. All six trials were valid.

| Repetition | Policy | Application latency (s) | Total actor running time (s, sum over 5 actors) | Lifecycle overhead (s, sum over 5 actors) |
| ---: | --- | ---: | ---: | ---: |
| 1 | Completion-wake | 2.608 | 2.134 | 6.512 |
| 1 | Always-on | 2.314 | 11.209 | 2.818 |
| 2 | Completion-wake | 2.491 | 1.666 | 5.920 |
| 2 | Always-on | 2.352 | 11.412 | 3.540 |
| 3 | Completion-wake | 2.415 | 1.465 | 4.952 |
| 3 | Always-on | 2.289 | 11.129 | 2.601 |
| Mean | Completion-wake | 2.505 | 1.755 | 5.794 |
| Mean | Always-on | 2.318 | 11.250 | 2.986 |

In this synthetic wait-bound workload, completion-wake reduced observed total
actor running time by 84.4% and added 0.186 seconds to mean application
latency. It also increased aggregate resume/suspend transition time because it
performs an extra suspend/resume cycle. With only three paired repetitions,
these are descriptive observations, not stable percentiles or statistical
estimates.

Generated evidence is under `artifacts/five-actor/`:

- `substrate-lifecycle.jsonl`: unmodified API-server log records used as input
- `trial-manifest.json`: trial boundaries, order, turns, and assumptions
- `comparison.json` and `comparison.csv`: parsed per-trial and per-actor data
- `actor-worker-seconds.svg`: total actor running-time comparison with labeled axes
- `application-latency.svg`: end-to-end latency comparison with labeled axes

This comparison establishes that completion-driven suspension removes actor
running time during a deterministic wait and quantifies its local
lifecycle/latency tradeoff. It does not establish GPU, HBM, KV-cache,
throughput, TTFT, production cost, or real llm-d inference effects.

## Remaining evidence before broader claims

- Increase paired repetitions before reporting p50/p95 or confidence bounds.
- Repeat at 20 actors to expose scheduler and worker-pool contention.
- Add explicit notification-attempt and duplicate-delivery totals to the
  generated aggregate report (the current repeated run checks application
  completion count but does not inject duplicates).
- Replace the deterministic broker with llm-d-async only after the lifecycle
  mechanism and measurement contract are accepted.
- Keep TTFT, token throughput, cache, HBM, and GPU claims out until a real
  accelerator-backed inference arm exists.

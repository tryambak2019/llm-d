# One-actor validation record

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

## Evidence still required

- Derive actor running intervals from Substrate lifecycle telemetry rather
  than controller wall time.
- Repeat enough times to report p50 and p95 wake latency.
- Run otherwise identical 5-actor and 20-actor arms.
- Record lost results, notification attempts, duplicate deliveries, and unique
  completed turns in one generated summary.
- Keep TTFT, token throughput, cache, HBM, and GPU metrics out of the report.

After the runs, `agent-1` was explicitly returned to
`ACTOR_STATE_SUSPENDED`. The cluster was left running for repeatability.

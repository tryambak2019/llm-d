# Topology 2 bounded mechanism review

- **Methods:** Deterministic protocol gate, real Agent Substrate gate, live
  native Responses lifecycle, and schema-2 CPU KV retention
- **Native live repetitions:** 1 bounded lifecycle
- **KV retention repetitions:** 2 independent lifecycles with rotated replay
  order
- **Actors per live test:** 5
- **Inference contract:** Native `function_call` and `function_call_output`
- **Model:** Qwen/Qwen3-1.7B at a pinned revision
- **Accelerator:** 1 NVIDIA L4 per counted live lifecycle
- **Publication:** Security-reduced reports with SHA-256 bindings to retained
  local evidence

## Topology 1 baseline carried forward

Topology 1 established the actor-lifecycle trade-off between keeping actors
running and suspending them during inference. That result motivates the
cross-plane contracts assessed below; it does not itself establish KV control.

![Topology 1 comparison of the always-on and wake-on-completion critical paths, actor-active timelines, actor-worker time, and completion time.](../agentic-lifecycle-poc/artifacts/modal-topology1-actors/topology1-resource-latency-tradeoff.svg)

## Roadmap and contract coverage

![Coverage matrix for authenticated identity, transport, and the seven proposed Topology 2 signals.](evidence/review-plots/protocol-contract-coverage.svg)

**Roadmap decision:** component mechanisms exist for six requirements, but no
specified cross-plane contract is fully integrated. Identity and transport are
the prerequisites for completing and testing the seven signals.

## Bounded live path

```text
live native Responses call
  -> strict tool validation
  -> current session-to-actor mapping
  -> one durable real-actor effect
  -> function_call_output continuation
  -> final model response
```

![Actor worker time, lifecycle overhead, attempts, operations, effects, committed replay, and restart recovery for the bounded live lifecycle.](evidence/review-plots/live-mechanism-accounting.svg)

**Contract decision:** the causal and recovery contracts work in the bounded
run. The larger lifecycle-overhead component is descriptive, not a production
latency conclusion; optimization should follow repeated integrated runs.

## KV retention feasibility

![Replay TTFT for forward and reverse replay orders across two independent CPU KV retention lifecycles.](evidence/review-plots/kv-retention-feasibility.svg)

**Feasibility decision:** the connector retained and restored every tested
prefix under the fixed pressure workload. This supports the bounded storage
contract, but it does not prove session-directed demotion or prefetch.

## Safety budget feasibility

![GPU-time and cost utilization relative to the predeclared native and KV lifecycle caps.](evidence/review-plots/bounded-budget-utilization.svg)

**Experiment decision:** the bounded studies fit their safety ceilings with
headroom. Those ceilings are experiment controls, not production cost or
capacity targets.

## Demonstrated

- A pinned live model selected strict state tools through the native Responses
  protocol.
- Five real suspended Agent Substrate actors each committed one durable effect
  and completed one result-bound model continuation.
- Duplicate delivery replayed a committed result without a second effect.
- One injected external-loop restart recovered durable turn state before the
  continuation completed.
- Negative controls rejected malformed calls, wrong tenants, and stale session
  epochs without actor effects.
- Cleanup stopped the inference runtime and left all five actors suspended.
- Two independent fixed-pressure lifecycles completely retained four
  approximately 8K sessions in a 24 GiB CPU KV tier under an enforced 44 GiB
  memory ceiling.

## Protocol completion status

The bounded mechanisms above do not complete the full
[llm-d and Agent Substrate proposed protocol](https://docs.google.com/document/d/1TUw9bFomkUlwEdARbaxv9fu-i87615xoNnIx2NPdkBM/edit).
The remaining protocol work is:

- derive the shared session key from an authenticated actor identity rather
  than the experiment harness;
- define and integrate a versioned cross-plane signal stream;
- publish model-wait, tool-start, turn-end, and InferencePool-saturation
  signals from the router;
- publish actor-suspended, actor-resuming, and actor-deleted-or-crashed signals
  from Agent Substrate;
- add session-addressable KV demote, prefetch, and release controls; and
- validate signal loss, timer fallback, admission control, and the remaining
  actor/router crash and race boundaries.

## Out of scope

- Production identity, authorization, multi-tenancy, or placement integration
- Production reliability, capacity, throughput, or latency percentiles
- Complete crash, reorder, concurrent recovery, deletion, or broker-loss safety
- A claim that CPU KV retention is session-directed demotion or prefetch
- A claim that the seven-signal Topology 2 protocol is complete

For detailed measurements and interpretation, see
[RUN-RESULTS-20261212.md](RUN-RESULTS-20261212.md). The current capability and
gap assessment is in [evidence/EVIDENCE-MAP.md](evidence/EVIDENCE-MAP.md).
Machine-readable sanitized evidence is under
[evidence/native-live-bounded/](evidence/native-live-bounded/) and
[evidence/kv-tier-schema2/](evidence/kv-tier-schema2/).

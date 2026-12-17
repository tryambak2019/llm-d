# Topology 2 bounded mechanism review

- **Methods:** Deterministic protocol gate, real Agent Substrate gate, live
  native Responses lifecycle, schema-2 CPU KV retention, deployed zero-GPU
  cross-plane gate, and one bounded integrated L4 lifecycle
- **Successful live validation lifecycles:** 2 total: one earlier five-actor
  mechanism lifecycle and one integrated single-actor lifecycle
- **Integrated validation boundary:** 1 run, 1 dedicated actor, 1 EPP, and 1
  NVIDIA L4 allocation
- **Earlier live attempt history:** 3 excluded failed attempts preceded the
  successful five-actor mechanism lifecycle
- **KV retention repetitions:** 2 independent lifecycles with rotated replay
  order
- **Inference contract:** Native `function_call` and `function_call_output`
- **Model:** Qwen/Qwen3-1.7B at a pinned revision
- **Accelerator:** 1 NVIDIA L4 per counted live lifecycle
- **Publication:** Security-reduced reports containing SHA-256 bindings recorded
  at run time; current raw-evidence availability is stated per lifecycle below

## Topology 1 baseline carried forward

Topology 1 established the actor-lifecycle trade-off between keeping actors
running and suspending them during inference. That result motivates the
cross-plane contracts assessed below; it does not itself establish KV control.

![Topology 1 comparison of the always-on and wake-on-completion critical paths, actor-active timelines, actor-worker time, and completion time.](../agentic-lifecycle-poc/artifacts/modal-topology1-actors/topology1-resource-latency-tradeoff.svg)

## Roadmap and contract coverage

![Coverage matrix for authenticated identity, transport, and the seven proposed Topology 2 signals.](evidence/review-plots/protocol-contract-coverage.svg)

**Validation decision (2026-12-16):** one bounded integrated
Router-to-Substrate actor-control lifecycle satisfied its declared functional
acceptance criteria. The router emitted all four in-scope signals from live
observation, mutually authenticated transport delivered them to Agent
Substrate, and Substrate policy caused real actor suspend/resume control. The
three reverse-direction signals and real session-directed KV control remain
outside this bounded validation.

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

## Integrated GPU validation

The validation run used one digest-pinned NVIDIA L4 function and the pinned
Qwen/Qwen3-1.7B revision. The live model selected `state_put`; the external
loop validated the call, dispatched it to the dedicated real actor, observed
one durable effect, submitted the tool result for continuation inference, and
completed the turn.

| Acceptance property | Status | Evidence or limitation |
| --- | --- | --- |
| Tool selection, actor dispatch, durable effect, continuation | Passed | `state_put` executed once on the dedicated actor and the result reached continuation inference. |
| Router signals 1–4 from real observations | Passed with limitation | Seven records covered all four signals; control-plane records lacked the workload correlation digest. |
| Substrate policy to actor control | Passed | `suspend(model_wait)` and `resume(tool_call)` completed without control errors. |
| Router workload identity and mTLS | Passed | Every selected signal used the expected SPIFFE principal; the pre-GPU gate rejected spoof-only identity. |
| Runtime identity | Passed after revalidation | One function and one container used the pinned image and model revision; the original collector double-counted one readiness event. |
| Request bound | Passed | 2 requests observed; maximum 3. |
| GPU-time bound | Passed | 161-second conservative window; maximum 240 seconds. |
| Cleanup | Passed | The app stopped, the bridge was deleted, and zero GPU containers remained. |
| Disposable credential cleanup | Passed | Proxy-token deletion was independently verified. |
| End-to-end signal correlation | Not validated | Association used actor UID and the bounded capture window rather than a correlation field in each control-plane record. |
| Real session-directed KV control | Not exercised | The deterministic protocol model exercised demote, prefetch, and release operations, and separate runs established retention/prefetch feasibility; no real session-addressed control path ran end to end. |
| Integrated raw-evidence availability | Unavailable for independent review | As of 2026-12-17, the original run path is documented, but no local or archived copy of the raw bundle has been verified. |

The workload lifecycle took 145.744518 seconds: 140.007233 seconds for the
cold-start-inclusive tool-selection request, 4.413392 seconds for continuation,
and 1.323893 seconds outside inference. These values characterize one bounded
run and are not latency percentiles.

The original runner returned nonzero after the successful workload because it
read two byte-identical overlapping provider-log snapshots and counted their
single readiness record twice. Commit `41f8d399` deduplicates identical log
lines while retaining distinct readiness events. The recorded results state
that the unchanged captured logs passed all six runtime-identity checks during
offline revalidation at the time. The original failed report was preserved
without rewrite at run time, but as of 2026-12-17 no current copy has been
verified.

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
- A real L4 model selected and completed a state tool through the integrated
  router, bridge, external loop, and dedicated Agent Substrate actor.
- The router emitted `session_waits`, `inference_pool_saturation`,
  `tool_call_started`, and `turn_ended` from the real workload.
- The authenticated Substrate policy suspended the actor during model wait and
  resumed it for the tool call without control or reconciliation errors.
- Provider calls, stats, billing, GPU metrics, vLLM metrics, router metrics,
  Kubernetes diagnostics, and cleanup evidence were collected.

## Validation status and residual work

One bounded integrated Router-to-Substrate actor-control lifecycle, using one
dedicated actor, satisfied its declared functional acceptance criteria. The
result does not validate the complete Topology 2 design.

The following residuals are outside the validated scope:

- the workload correlation digest is continuous through the inference bridge,
  but is not carried as a field into the control-plane signal records; the
  bounded run associates them using actor UID and the captured run window;
- signals 5–7 from Agent Substrate toward the router are outside this validation
  scope;
- the deterministic protocol model and separate CPU-offload studies do not
  establish a real session-addressed KV demote, prefetch, or release path;
- repeated-duration reliability, multi-EPP durability, complete loss/reorder
  fault coverage, and production capacity/SLO qualification remain future work;
- a policy that requires one patched harness process to exit zero would require
  another authorized GPU run; the technical result here uses unchanged
  artifacts revalidated after the collector-only fix; and
- the integrated raw bundle has no verified current archive location, so its
  measurements cannot presently be independently recalculated from raw data.

## Out of scope

- Production reliability, capacity, throughput, or latency percentiles
- Complete crash, reorder, concurrent recovery, deletion, or broker-loss safety
- A claim that CPU KV retention is session-directed demotion or prefetch
- A claim that all seven proposed signals or directed KV controls are complete

For the integrated validation measurements and interpretation, see
[RUN-RESULTS-20261216.md](RUN-RESULTS-20261216.md). Earlier mechanism results
are in [RUN-RESULTS-20261212.md](RUN-RESULTS-20261212.md), and the composition
decision is in [RUN-RESULTS-20261214.md](RUN-RESULTS-20261214.md). The current
capability and gap assessment is in
[evidence/EVIDENCE-MAP.md](evidence/EVIDENCE-MAP.md).
Machine-readable sanitized evidence is under
[evidence/native-live-bounded/](evidence/native-live-bounded/) and
[evidence/kv-tier-schema2/](evidence/kv-tier-schema2/).

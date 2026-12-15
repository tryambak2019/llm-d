# Topology 2 bounded mechanism review

- **Methods:** Authenticated-identity and lifecycle-reconciliation zero-GPU
  gates, deterministic protocol gate, real Agent Substrate gate, live native
  Responses lifecycle, and schema-2 CPU KV retention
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

## Existing-precedent composition

![Coverage matrix separating reusable main-branch mechanisms, implemented adapters, and remaining router gaps.](evidence/review-plots/protocol-contract-coverage.svg)

**Roadmap decision:** do not introduce a parallel signal protocol or directed
KV API for the next validation. Reuse Agent Substrate actor JWTs and lifecycle
events, llm-d agent identity and Thunder Agent admission, and vLLM native CPU
offload. The new zero-GPU adapter verifies ES256/RS256 actor tokens, derives an
actor-scoped session key, treats lifecycle events as reconciliation triggers,
and repairs from authoritative actor state. The immediate component gaps are
an ingress-to-agent-identity binding and an idempotent router-accounting release
hook. Multi-EPP ledger durability remains a later production gate.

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

## Composition completion status

The bounded mechanisms above still do not establish a production deployment.
The next work is narrower than the original seven-signal proposal:

- deploy the tested actor-JWT verifier at the llm-d trust boundary and publish
  its derived key through the existing `agent-identity` path;
- connect the tested lifecycle adapter to authoritative Agent Substrate
  read/list operations and the existing router session ledger;
- add an idempotent accounting release operation for explicit session end,
  actor deletion, and actor crash;
- validate the composition with one EPP, Thunder Agent, session affinity, and
  automatic CPU KV offload; and
- add a new transport or directed KV controls only if measured recovery,
  retention, or replay requirements fail.

## Out of scope

- Production identity, authorization, multi-tenancy, or placement integration
- Production reliability, capacity, throughput, or latency percentiles
- Complete concurrent recovery or multi-EPP failover safety
- A claim that CPU KV retention is session-directed demotion or prefetch
- A claim that the authenticated adapter is deployed in llm-d Router

For detailed measurements and interpretation, see
[RUN-RESULTS-20261212.md](RUN-RESULTS-20261212.md). The existing-precedent
composition result is in [RUN-RESULTS-20261214.md](RUN-RESULTS-20261214.md).
The current capability and gap assessment is in
[evidence/EVIDENCE-MAP.md](evidence/EVIDENCE-MAP.md).
Machine-readable sanitized evidence is under
[evidence/native-live-bounded/](evidence/native-live-bounded/) and
[evidence/kv-tier-schema2/](evidence/kv-tier-schema2/).

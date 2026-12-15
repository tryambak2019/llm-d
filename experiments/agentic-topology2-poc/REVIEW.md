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

## Bounded live path

```text
live native Responses call
  -> strict tool validation
  -> current session-to-actor mapping
  -> one durable real-actor effect
  -> function_call_output continuation
  -> final model response
```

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

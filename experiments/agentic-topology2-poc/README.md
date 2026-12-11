# Agentic Topology 2 PoC

This bounded PoC separates an external agent loop from session-pinned Agent
Substrate tool actors:

```text
external loop
  owns history, inference connection, model credentials, and session mapping
       |
       | stateful tool call only
       v
atenet-router -> suspended session actor -> durable tool effect/result
```

Pure Q&A and history reads stay in the external loop. They do not contact a tool
actor. The actor image contains no model client or model credential.

## Claim ladder

1. **Protocol gate:** deterministic external inference plus five local HTTP tool
   actors validates identity mapping, external history, serialized stateful
   tools, durable results, duplicate replay, and injected reply loss. This stage
   has no Agent Substrate lifecycle and no LLM.
2. **Substrate gate:** the same workload runs through five real suspended actors
   and measures authoritative lifecycle transitions.
3. **Conditional live inference:** after both local gates pass, the external
   loop may use the existing authenticated Envoy -> llm-d EPP -> vLLM Modal
   route. Modal is never launched by GitHub Actions.

## Run the protocol gate

The HTTP tests bind temporary localhost ports.

```bash
cd experiments/agentic-topology2-poc
PYTHONPATH=. python3 -m unittest discover -s tests -v
PYTHONPATH=. python3 -m poc.protocol_gate \
  --output-dir artifacts/protocol-gate
```

`protocol-gate.json` contains the assertions and `events.jsonl` contains the
shared event vocabulary. The output explicitly labels this as deterministic
protocol evidence rather than Substrate or LLM evidence.

## Durable effect model

Each tool operation is keyed by tenant, session, turn, tool call, and actor
generation. SQLite uses WAL mode, `synchronous=FULL`, and one transaction for
the state mutation and replayable result. A duplicate with the same arguments
returns the committed result. Reusing the key with different arguments is a
conflict.

The PoC supports `state_put` and `state_get`. It does not claim exactly-once
execution for arbitrary shell commands.

## Staged GitHub build

`.github/workflows/agentic-topology2-staged.yaml` has independent resumable
jobs:

1. Run protocol tests and upload deterministic evidence.
2. Build, attest, sign, and cache the small Linux/AMD64 tool-actor image.
3. Build the much larger Modal inference runtime only when a manual dispatch
   sets `build_modal_runtime=true`.

The actor and Modal images use separate registry caches. Ordinary source changes
therefore do not rebuild or pull the GPU runtime. The existing immutable
Topology 1 runtime remains reusable when its router, EPP, Envoy, vLLM, and model
inputs are unchanged.

No workflow allocates Modal CPU or GPU. A later local command must explicitly
import an immutable image digest and start Modal.

## Boundaries

- No GPU, KV-cache, TTFT, throughput, cost, or production claim is supported by
  the protocol gate.
- `CRASHED` is recoverable; only explicit session deletion is terminal.
- Correlation identifiers are not credentials.
- The external runtime serializes stateful tool calls within one session.
- A live Modal run requires a separate explicit decision after local evidence.

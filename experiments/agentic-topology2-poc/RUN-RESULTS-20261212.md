# Topology 2 local causal-gate result

## Execution record

The local run used the revisions recorded in `REPRODUCIBILITY.md` and Python
3.14.5 on macOS. No Modal resource, GPU, Kubernetes cluster, or Agent Substrate
deployment was contacted.

```text
Test command: PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m unittest discover -s tests -v
Result: 53 tests passed
Elapsed: 9.294 seconds

Gate command: PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m poc.causal_gate --output-dir artifacts/causal-gate-20261212
Result: passed
Sessions: 5
Gate elapsed: 0.041575 seconds
```

The generated evidence remains under the ignored local `artifacts/` directory
because it contains run-specific UUIDs and timestamps. The stable result is:

| Assertion | Result |
| --- | --- |
| Five causal session turns complete | pass |
| History is user → tool call → tool result → assistant | pass for all five |
| Durable state value and version are correct | pass for all five |
| Exactly one state effect per session | pass |
| Reply loss is retried | two attempts, one effect, committed result replayed |
| Malformed model-shaped call reaches no actor | pass |
| Wrong tenant is rejected | pass |
| Stale session epoch is rejected | pass |

## Claim supported by this run

The experiment harness can turn one typed model-shaped tool call into one
validated, durable actor effect and feed the durable result into a continuation
request. It preserves the result under deterministic reply loss.

Confidence is **9/10** for that bounded deterministic claim. The score is high
because every causal edge has correlated identifiers, durable state and history
are inspected, and the negative path proves validation precedes dispatch. One
point is withheld because the producer and actors are local test doubles rather
than a live LLM response and Agent Substrate lifecycle.

## Claims not supported by this run

This run does not prove native llm-d tool calling, real Agent Substrate
suspend/resume on the causal path, external-loop crash recovery, production
identity, session-directed KV placement, or production capacity/reliability.
Those boundaries are mapped to separate follow-up changes in
`REPRODUCIBILITY.md`.

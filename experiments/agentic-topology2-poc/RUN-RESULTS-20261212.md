# Topology 2 local causal-gate results

## Deterministic local-actor result

The Stage A run used Python 3.14.5 on macOS. It contacted no Modal resource,
GPU, Kubernetes cluster, or Agent Substrate deployment.

```text
Test command: PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m unittest discover -s tests -v
Historical Stage A result: 53 tests passed
Current suite after restart and proxy-retry coverage: 55 tests passed
Current elapsed: 10.345 seconds

Gate command: PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m poc.causal_gate --output-dir artifacts/causal-gate-20261212
Result: passed
Sessions: 5
Gate elapsed: 0.041575 seconds
```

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

The Stage A claim is that the harness can transform one typed model-shaped tool
call into one validated durable local-actor effect and feed the durable result
into continuation inference. Confidence remains **9/10** for that bounded
claim. Stage A alone does not establish Agent Substrate lifecycle behavior.

## Real Agent Substrate causal result

Committed implementation revisions:

```text
llm-d: 5368213b8162598005e91701474f2e8be0ce6da4
Agent Substrate: 5641b74d36bb902076da2c521f98816ee3237804
```

Reproduction command:

```bash
ATE_CLI=/path/to/kubectl-ate \
  TOPOLOGY2_RESULTS_DIR="$PWD/artifacts/substrate-causal-reproduction" \
  scripts/run-substrate-causal.sh
```

The committed-source run `substrate-causal-1797110419321079000` passed:

| Assertion | Result |
| --- | --- |
| Five typed causal turns through real actors | pass |
| Authoritative lifecycle reconciliation | valid; eight transitions per actor |
| Actor wake before validated call | none |
| Final actor state | all five suspended |
| Durable history | user → tool call → tool result → assistant for all five |
| Actor 1 lost reply | two attempts, one operation, one effect, stored result replayed |
| Actor 2 external-loop restart | durable result recovered; continuation completed; one effect |
| Actors 3–5 | one attempt, one operation, one effect each |
| Malformed, wrong-tenant, and stale-epoch controls | rejected with unchanged actor counters |
| Actor worker time | 4.203039 seconds aggregate |
| Lifecycle overhead | 6.446143 seconds aggregate |
| Failures or telemetry errors | none |

The first attempted Stage B lifecycle is invalid and excluded. It exposed that
the Substrate proxy represents the injected post-commit disconnect as HTTP 503
rather than a raw socket error. The external loop now retries only explicit
gateway failures 502, 503, and 504 with the same causal identity. Both the
invalid attempt and passing reruns returned all actors to suspended state.

Confidence is **9/10** for local deterministic P0 mechanism closure: a typed
call caused the correct real actor lifecycle, one durable effect, result-bound
continuation, lost-reply replay, and restart recovery. One point is withheld
because inference remains scripted rather than a live structured llm-d model
response, and the fault matrix covers one external-loop crash boundary rather
than all actor/orchestrator races.

## Evidence retention

Run-specific UUIDs, timestamps, SQLite state, actor container logs, application
events, and authoritative lifecycle logs remain under ignored `artifacts/`
directories. The committed-source Stage B evidence is copied into the
standalone harness under `artifacts/substrate-causal-20261212-v3`.

## Claims not supported

These runs do not prove native llm-d tool calling, production identity,
session-directed KV placement, complete crash/race safety, or production
capacity/reliability. Those boundaries are mapped to separate follow-up changes
in `REPRODUCIBILITY.md`.

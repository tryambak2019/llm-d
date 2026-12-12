# Topology 2 reproducibility and change boundary

## Pinned source baseline

The deterministic causal result is based on these repository revisions:

| Repository | Reference | Revision |
| --- | --- | --- |
| llm-d | local `origin/main` | `7921182b690e0fa97d79b14ebed1233118a9f5e0` |
| Agent Substrate | local `main` and `origin/main` | `5641b74d36bb902076da2c521f98816ee3237804` |
| llm-d experiment branch before this change | `poc/llm-d-agentic-topology2` | `28d878bb05ccf93cf98fc47ee9aedcdf7e8e84a5` |

These are locally resolved Git references. Reproduction should record fresh
remote references if the named branches advance.

## Reproduce the local result

From `experiments/agentic-topology2-poc`:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. \
  python3 -m unittest discover -s tests -v

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. \
  python3 -m poc.causal_gate --output-dir artifacts/causal-gate
```

The tests use temporary SQLite databases and localhost HTTP ports. The causal
gate starts five isolated actor services, runs the sessions concurrently, and
writes `causal-gate.json` plus `events.jsonl`. A passing result requires:

- one typed model-shaped tool call per session;
- strict tool and argument validation before dispatch;
- one committed state effect per session;
- four durable history entries: user, assistant tool call, tool result, final
  assistant response;
- a continuation inference request after the tool result;
- replay of a deliberately lost reply with two attempts and one effect;
- rejection of malformed output, wrong-tenant lookup, and stale session epoch.

The committed evidence is intentionally small enough to review. UUIDs and wall
times vary between runs; status, assertion fields, history roles, operation
counts, values, and versions are deterministic.

## What works without changes to either main branch

The existing llm-d completion route supports external inference and the prior
live evidence uses it with a pinned Qwen3-1.7B runtime. The existing Agent
Substrate APIs support creating, addressing, suspending, resuming, and deleting
session actors with durable actor storage. The prior live experiment combines
those unchanged capabilities in an external loop and demonstrates selective
actor wake-up.

Neither repository main branch supplies the model-to-tool orchestration loop.
The external harness owns session history, the inference connection, the
session-to-actor mapping, validation, idempotent dispatch, and continuation.
This is an architectural placement choice, not evidence of an upstream defect.

## Changes made in this experiment branch

The causal gate adds only harness behavior:

- a typed `InferenceResponse` and `ToolCall` boundary;
- exact schemas for `state_get` and `state_put`, without parsing free-form
  model text as JSON;
- a serialized causal turn from tool selection through final continuation;
- `session_epoch` in mapping, dispatch, actor validation, events, and durable
  idempotency identity;
- migration of legacy five-field idempotency keys to the epoch-aware format;
- deterministic negative and lost-reply cases with machine-readable evidence.

The scripted producer is deliberately labelled as non-LLM evidence. It proves
the orchestration and durability invariant while removing model variability.

## Results that still require changes or additional integration

| Desired claim | Missing evidence or capability | Correct change location |
| --- | --- | --- |
| A live model tool call causes the actor effect | The deployed `/v1/completions` path returns text; the experiment has not established a native, typed tool-call response on that pinned runtime | inference adapter or supported llm-d/vLLM tool-calling configuration, then a live gate |
| A real suspended actor performs the causally selected call | The causal gate uses local actors; the existing Substrate gate scripts calls independently of model output | harness integration that feeds the typed causal call through the existing Substrate mapping |
| Multi-turn crash recovery is safe | The result is durable, but recovery of an external-loop crash between commit and continuation is not exercised | external-loop turn journal and restart test |
| Mapping ownership is production-authenticated | Tenant identity is asserted by the harness and checked by the actor, not derived from a production identity plane | deployment authentication and authorization design |
| KV placement follows session lifecycle | Existing KV offload is content-addressed and automatic, not session-directed | llm-d/vLLM routing and connector capability, with a separate bounded contract |
| Production reliability and capacity | Five deterministic sessions and the bounded Modal studies are not p95/p99 or fleet evidence | admission-controlled load study across independent lifecycles and failures |

## Pull-request decomposition

Keep the causal harness change separate from component proposals. Its reviewable
claim is: the external architecture can enforce one validated durable effect
and continue inference from that result under deterministic reply loss.

A live structured-tool integration should be a second change after confirming
the supported API and model template. A Substrate change is justified only if
that integration identifies a missing lifecycle, identity, or addressing
primitive; the current evidence does not identify one. Session-directed KV
placement is an independent proposal because it changes cache control rather
than tool-call correctness.

This decomposition prevents the successful harness result from being used to
claim native upstream orchestration, production reliability, or complete
Topology 2 closure.

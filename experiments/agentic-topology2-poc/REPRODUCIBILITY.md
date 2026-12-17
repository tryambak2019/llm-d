# Topology 2 reproducibility and change boundary

## Pinned source baseline

The deterministic causal result is based on these repository revisions:

| Repository | Reference | Revision |
| --- | --- | --- |
| llm-d | local `origin/main` | `7921182b690e0fa97d79b14ebed1233118a9f5e0` |
| Agent Substrate | local `main` and `origin/main` | `5641b74d36bb902076da2c521f98816ee3237804` |
| llm-d experiment branch before this change | `poc/llm-d-agentic-topology2` | `28d878bb05ccf93cf98fc47ee9aedcdf7e8e84a5` |
| real-Substrate causal implementation | `poc/llm-d-agentic-topology2` | `5368213b8162598005e91701474f2e8be0ce6da4` |
| native Responses/Substrate implementation | `poc/llm-d-agentic-topology2` | `604cc00e51996f476ea4911b869758de785437dc` |

These are locally resolved Git references. Reproduction should record fresh
remote references if the named branches advance.

The existing-precedent composition was assessed separately against upstream
main at these fetched revisions on 2026-12-14:

| Repository | Revision | Reused boundary |
| --- | --- | --- |
| llm-d | `3ad35e52` | Agent identity, session affinity, Thunder Agent, native KV offload |
| llm-d-async | `e9dff7d` | At-least-once, generation identity, fencing, additive compatibility |
| Agent Substrate | `a5e8a37ba` | Actor JWT, OIDC/JWKS, lifecycle events, authoritative actor state |

Those revisions ground the architecture decision; they do not rewrite the
older revisions bound into the already-published live evidence.

## Reproduce the local result

From `experiments/agentic-topology2-poc`:

```bash
python3 -m pip install --requirement requirements-protocol.txt

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. \
  python3 -m unittest discover -s tests -v

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. \
  python3 -m poc.causal_gate --output-dir artifacts/causal-gate

ATE_CLI=/path/to/kubectl-ate \
  TOPOLOGY2_RESULTS_DIR="$PWD/artifacts/substrate-causal-reproduction" \
  scripts/run-substrate-causal.sh

ATE_CLI=/path/to/kubectl-ate \
  TOPOLOGY2_RESULTS_DIR="$PWD/artifacts/native-substrate-reproduction" \
  scripts/run-native-substrate.sh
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

The real-Substrate gate requires the existing local kind context, atespace,
five `topology2-agent-*` actors, and `kubectl-ate`. It does not deploy or replace
actors. The runner uses existing actor proxies, records baseline counters,
performs the causal turns, and synchronously suspends every actor during normal
completion and best-effort failure cleanup.

The native protocol runner reuses that harness and starts a localhost fixture
that implements the structured `/v1/responses` objects used by llm-d's
Agentic API. It records five initial `function_call` responses and five
`function_call_output` continuations. The provider response ID is stored in the
SQLite turn journal, so the injected external-loop restart recovers without
in-memory provider state. The fixture is synthetic and cannot establish that a
model will select the correct tool.

`scripts/run-native-capability-preflight.sh` is the required offline gate for
the separate live runner. It binds local vLLM tag `v0.31.0` to revision
`db9527a46873454610df6dbedf79a36d6bf1a7f6`, verifies the Responses route,
required and named tool choices, Hermes/Qwen3 parsers, Qwen3 template arguments,
`previous_response_id` support, and the runtime's
`VLLM_ENABLE_RESPONSES_API_STORE=1` setting. It also binds the report to the
non-thinking, 256-output-token Qwen3 sampling contract. Its report explicitly
attests that no network request or GPU allocation occurred. A live run
additionally requires local endpoint and proxy-auth environment variables and
never writes their values to evidence.

`scripts/run-live-native-bounded.sh` is the only complete paid lifecycle entry
point. It requires the exact per-run authorization value
`TOPOLOGY2_GPU_RUN_AUTHORIZED=one-live-native-lifecycle` before any Modal CLI
call. Before that call it requires the pinned `kubectl-ate` executable and
Substrate source revision, a reachable local context and API server, and five
named suspended actors. It runs the complete synthetic native fixture through
those actors and rechecks suspension after the fixture. It attests a fresh
deployment with zero tasks and containers, starts the
600-second watchdog, requires one exact tool-selection canary, and then invokes
the five-actor live runner. The dedicated native Function has a 900-second
timeout, leaving the independent watchdog as the tighter bound. Every run uses
a unique App name. The canary exposes only the strict `state_put` tool and
forces its named choice; ordinary initial turns require a tool call, disable
parallel calls and Qwen3 thinking, and use the pinned Qwen3 sampling values.
Cleanup targets the captured App ID and the final report fails unless the App
reaches zero tasks with no running containers and the captured logs contain
exactly one Function and one container identity. This makes a platform runtime
replacement a failed evidence lifecycle rather than an implicit retry.
The canary report classifies known response-validation failures with a fixed
category and does not retain the exception message or model-authored text. For
an HTTP failure it retains only the status metadata and a body digest. A
separate ignored, mode-0600 local diagnostic retains the response reason, body,
and non-credential response headers so proxy-generated failures remain
explainable without publishing operational values.
The `live-native` arm of `poc.modal_proxy_run` creates the endpoint proxy token
in memory, scopes it to `main`, and deletes it in `finally`; token identifiers
and values are absent from the maintainer-facing reports.

## What works without changes to either main branch

The existing llm-d completion route supports external inference and the prior
live evidence uses it with a pinned Qwen3-1.7B runtime. The existing Agent
Substrate APIs support creating, addressing, suspending, resuming, and deleting
session actors with durable actor storage. The prior live experiment combines
those unchanged capabilities in an external loop and demonstrates selective
actor wake-up. The committed-source Stage B result additionally demonstrates
that typed deterministic inference can cause the real actor wake/effect/result
path and continuation without changing Agent Substrate.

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
- a durable external-loop turn journal and restart from the
  post-result/pre-continuation boundary;
- authoritative real-actor lifecycle and container-effect reconciliation.
- a strict native Responses adapter that rejects malformed argument JSON and
  mixed tool/text responses;
- durable provider response identity and stateless continuation recovery;
- a native wire-protocol transcript through the five real actors, explicitly
  labelled as synthetic non-model evidence.

The scripted producer is deliberately labelled as non-LLM evidence. It proves
the orchestration and durability invariant while removing model variability.

## Reusable CPU/GPU runtime build boundary

The manually dispatched runtime job builds two Linux/AMD64 targets from one
Dockerfile:

| Target | Pinned vLLM 0.31.0 base | Runtime role |
| --- | --- | --- |
| `runtime-gpu` | `vllm/vllm-openai@sha256:a4a4c043...` | exact CUDA/L4 contract |
| `runtime-cpu` | `vllm/vllm-openai-cpu@sha256:80242483...` | optional CPU functional gate |

Each target has a separate GHCR BuildKit cache because its PyTorch and compiled
vLLM layers are backend-specific. Both targets reuse the pinned EPP, Envoy, and
configuration inputs. The workflow generates provenance and an SBOM, signs
both final digests, and uploads one manifest binding the two images to the same
source revision and their respective vLLM bases.

Model weights remain outside the images in the revision-marked Modal Volume.
This keeps image rebuilds independent of the invariant model snapshot and lets
the CPU and GPU functions mount identical weights read-only. Modal imports only
immutable `image@sha256` references. The CPU deployment is opt-in and does not
start an inference container until its authenticated endpoint receives a
request.

CPU execution is not ordered before GPU execution as an acceptance dependency.
It can add live model/tool evidence for a CPU-specific configuration, but it
cannot validate CUDA initialization, L4 memory, GPU kernels, or the pinned GPU
image. The deterministic gates followed by a bounded L4 preflight remain the
shortest causal path to the L4 claim.

## GPU-retention preflight and RCA boundary

The closure harness pins Modal Python/CLI 1.7.0 and the signed GPU OCI index
`sha256:077ddd9f...`. Before a GPU request, `modal function info --json` must
bind the supplied endpoint to `serve_topology1_offload_24g` and attest the L4
and exact 45,056 MiB request and hard limit. The first authenticated warm-up is the only allowed
pre-study GPU request. Its Function-scoped log must then attest the exact image,
model revision, vLLM 0.31.0, NVIDIA identity, 24 GiB connector configuration,
44 GiB requested hard limit, sampler interval, external-hit telemetry, and the
CPU-offload gauge. Store/load counters are lazy labeled series and are required
after the corresponding seed/replay phases, not before them. A mismatch stops
the App before the 29-request workload.

Each evidence directory retains:

- deployment and runtime preflight JSON;
- Modal App and Function metadata plus Function-ID-addressed calls, stats, and
  provider resource metrics;
- Function-scoped streamed and tail logs with Function and container IDs;
- redacted warm-up and all 29 request records with server-reported usage;
- vLLM, NVIDIA, cgroup-memory, and process-tree RSS time series;
- request-bracketed store/load/hit/allocation counter deltas;
- a wall-clock GPU window from the allocating request through successful App
  stop, plus GPU and memory cost estimates;
- the lifecycle report and, after two valid runs, the aggregate report.

The provider observability surfaces are deliberately diagnostic rather than a
validity dependency because Modal documents them as best-effort and potentially
delayed. The report's causal data comes from the pinned process's own vLLM
metrics and cgroup files. Modal CPU charges are reconciled from the retained
provider/billing export when available; the immediate estimate labels CPU as
excluded rather than presenting GPU-plus-memory as exact total cost.
The Function timeout and an independent local stop watchdog are both set to the
600-second lifecycle ceiling. Modal documents Function timeout enforcement as
potentially a few seconds late, so a watchdog trigger is itself a failed
lifecycle rather than acceptable evidence at the boundary.

Before allocating another GPU, reproduce the redacted runtime capability
inventory against the pinned closure image:

```bash
export TOPOLOGY2_RESULTS_DIR="$PWD/experiments/agentic-topology2-poc/artifacts/modal-runtime-probe-$(date -u +%Y%m%d-%H%M%S)"
experiments/agentic-topology2-poc/scripts/modal-runtime.sh probe-runtime
```

`probe-runtime` creates a 0.125-CPU, exact-512-MiB Function using the same
immutable registry digest as the GPU closure Function. It attaches no GPU,
model Volume, or application Secret. Its JSON contains allowlisted Modal
runtime values, redacted environment names, `/proc` cgroup identity and mount
information, resource limits, and explicit existence/read/error evidence for
cgroup-v1 and cgroup-v2 memory files. A parsing failure after Modal completion
can be recovered from `modal-runtime-probe.log`; do not rerun remote compute
only to regenerate the extracted JSON.

The revised memory gate requires an exact 44 GiB request and hard limit plus
complete execution in one container task, clean App stop, zero request and
allocation failures, and no watchdog or OOM termination. Cgroup peak,
process-tree RSS, and Modal provider percentiles remain diagnostics. This is an
explicit contract revision: a pass supports “successful under an enforced
44 GiB ceiling,” not an observed-peak claim.

## Results that still require changes or additional integration

The permanent security-reduced evidence index is
`evidence/EVIDENCE-MAP.md`. The schema-2 KV publication under
`evidence/kv-tier-schema2/` is verified in CI. Full raw Modal evidence remains
local and ignored; published raw SHA-256 hashes provide provenance without
exposing provider identities, endpoints, or logs.

| Desired claim | Missing evidence or capability | Correct change location |
| --- | --- | --- |
| The external loop consumes native typed tool-call responses | Closed for the Responses wire contract at `604cc00e`; five real actors passed, including persisted `previous_response_id` recovery | no additional harness protocol change required |
| A live model tool call causes the actor effect | The local native provider is a synthetic fixture, and the deployed experiment route remains text-only `/v1/completions` | run this adapter against a pinned llm-d/vLLM `/v1/responses` model endpoint |
| A real suspended actor performs the causally selected call | Closed for deterministic typed inference at `5368213b`; five actors passed with authoritative lifecycle evidence | no Agent Substrate component change required |
| Recovery after result commit and before continuation | Closed for the injected external-loop restart boundary; the durable result continued without another actor effect | additional boundary injections remain reliability hardening |
| Complete crash/race safety | Only one external-loop crash boundary is exercised; actor crash, reordered lifecycle actions, concurrent same-session recovery, and partial deletion remain untested | harness fault matrix before broader reliability claims |
| Mapping ownership is production-authenticated | Tenant identity is asserted by the harness and checked by the actor, not derived from a production identity plane | deployment authentication and authorization design |
| KV placement follows session lifecycle | Existing KV offload is content-addressed and automatic, not session-directed | llm-d/vLLM routing and connector capability, with a separate bounded contract |
| Production reliability and capacity | Five deterministic sessions and the bounded Modal studies are not p95/p99 or fleet evidence | admission-controlled load study across independent lifecycles and failures |

## Pull-request decomposition

Keep the causal harness change separate from component proposals. Its reviewable
claim is: the external architecture can enforce one validated durable effect
and continue inference from that result under deterministic reply loss.

A live structured-tool integration should replace only the fixture endpoint;
the native adapter and real-Substrate path are independently proven. A
Substrate change is justified only if live integration identifies a missing
lifecycle, identity, or addressing primitive; the current evidence does not
identify one. Session-directed KV placement is an independent proposal because
it changes cache control rather than tool-call correctness.

This decomposition prevents the successful harness result from being used to
claim native upstream orchestration, production reliability, or validation of
the broader Topology 2 design.

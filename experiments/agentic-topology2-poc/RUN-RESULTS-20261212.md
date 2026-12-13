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

## Native Responses protocol through real Agent Substrate

Committed implementation revisions:

```text
llm-d: 604cc00e51996f476ea4911b869758de785437dc
Agent Substrate: 5641b74d36bb902076da2c521f98816ee3237804
```

The committed-source run `substrate-causal-1797111770127436000` passed. Its
stage is `native-responses-real-substrate-protocol-gate`; the recorded scope
explicitly identifies the provider as a synthetic protocol fixture and makes
no LLM or GPU claim.

| Assertion | Result |
| --- | --- |
| Native initial Responses objects | five structured `function_call` objects |
| Native continuation objects | five `function_call_output` requests with `previous_response_id` |
| Real actor causal turns | five complete turns, one operation and one effect each |
| Actor 1 lost reply | two attempts, one effect, committed result replayed |
| Actor 2 external-loop restart | provider response ID recovered from SQLite; continuation completed |
| Negative controls | malformed call, wrong tenant, and stale epoch rejected |
| Authoritative lifecycle | valid; no errors; all five target actors suspended after cleanup |
| Actor worker time | 5.325299 seconds aggregate |
| Lifecycle overhead | 8.545293 seconds aggregate |
| Gate failures | none |

The transcript contains ten requests: five initial calls and five
continuations. The adapter rejects malformed JSON arguments, unsupported tool
shapes, and responses that mix a tool call with final text. The full suite has
60 passing tests.

Confidence is **9/10** that the external loop is compatible with the native
Responses tool-call wire contract and can drive the proven real-actor path.
One point is withheld because a fixture deterministically selects the tool;
model/template behavior on the pinned Qwen3 runtime remains unmeasured.

## Evidence retention

Run-specific UUIDs, timestamps, SQLite state, actor container logs, application
events, and authoritative lifecycle logs remain under ignored `artifacts/`
directories. The committed-source Stage B evidence is copied into the
standalone harness under `artifacts/substrate-causal-20261212-v3`.
The committed-source native protocol evidence is retained under
`artifacts/native-substrate-20261212-v2`.

## Claims not supported

These runs prove consumption of native response objects, but do not prove that
a live model produces the correct native tool call. They also do not prove
production identity, session-directed KV placement, complete crash/race safety,
or production capacity/reliability. Those boundaries are mapped to separate
follow-up changes in `REPRODUCIBILITY.md`.

## Modal KV-tier closure attempt 1 (invalid; excluded)

On 2026-12-12, commit `e50580f6bb60c2d19f8fe2d9a80f447a8b7b74e4`
was used to stage the pinned model and run the first live preflight against
Modal app `ap-iOGp0gIHc8DESPbtWqGxZN`. The immutable runtime image was
`sha256:077ddd9f5f8291de68332a6a5a71381e7d002e92a135ef35ab18e422d7c06f03`.
Modal function metadata and runtime logs agreed on one NVIDIA L4, 49,152 MiB
of configured memory, vLLM 0.31.0, Qwen3-1.7B revision
`70d244cc86ccca08cf5af4e1e306ecf908b1ad5e`, and exactly 25,769,803,776
bytes of CPU KV offload.

The attempt stopped during runtime preflight, before the 29-request study, and
is excluded from the two valid repetitions. One five-token warmup completed.
The conservative GPU allocation-to-stop upper bound was 228 seconds; the
600-second watchdog did not trigger. Modal reports the app stopped with zero
tasks.

The preflight correctly rejected the attempt for three reasons:

1. Modal did not expose a complete cgroup v1 or v2 memory evidence set to the
   container, so every sample recorded `memory:FileNotFoundError` and no
   lifecycle maximum. The CPU capability probe below later isolated the exact
   omission: cgroup-v1 current usage and limit exist, but
   `memory.max_usage_in_bytes` does not.
2. The first two metric samples, taken within approximately one second of the
   warmup completing, did not contain operation-backed vLLM KV offload
   counters. The pinned v0.31.0 source and Prometheus labeled-series semantics
   establish that these counters bind only after their corresponding operation;
   requiring them before seed/store and replay/load was a harness defect.
3. Cleanup queried Modal calls, stats, and provider metrics only after stopping
   the app. All three commands returned `App 'llmd-agentic-topology1' not
   found` because they used the deployment name. A later read-only query using
   captured Function ID `fu-t4FF1fKc16DehsBZUOhhrF` recovered historical stats
   and metrics, including one successful input, 222.87-second end-to-end
   latency, 221.76-second startup, and 27.19 GiB memory p99. Provider p99 is not
   a container maximum and does not satisfy the `memory.peak` gate.

The live function timeout was 600 seconds, but the generic nested `live_config`
recorded 900 seconds. The endpoint-ready event and Modal function metadata both
recorded the authoritative 600-second value; the duplicate manifest field must
be corrected to remove contradictory evidence.

Evidence remains locally under ignored directory
`artifacts/modal-kv-tier-validation-1-20261212-live`. No automatic rerun or
lifecycle 2 was started. A new paid attempt requires an explicit decision after
the strict `memory.peak` evidence source or an explicitly weaker memory contract
is resolved. Counter phase ordering, Function-ID provider exports, the exact
48 GiB hard limit, partial RSS capture, and the duplicate timeout field are
covered by the post-attempt harness correction.

## Modal CPU runtime capability probe

At 2026-12-12T19:14:19-05:00, a CPU-only Modal Function inspected the exact
pinned GPU closure image without attaching a GPU, model Volume, or application
Secret. The Function requested 0.125 CPU and an exact 512 MiB memory limit.
Modal run `ap-kBYELP8Yq17vVe0hPuwbGP` executed task
`ta-01M9PC02E7K7TNQQA03CT4FFTR` on AWS in `ap-south`, using Modal image
`im-USoD5IrNX4F4hnenNJSg3l` and registry digest
`sha256:077ddd9f5f8291de68332a6a5a71381e7d002e92a135ef35ab18e422d7c06f03`.

The runtime is gVisor on Linux 4.19 with cgroup v1. `/proc/self/cgroup` maps the
process into a task-specific memory cgroup, mounted at
`/sys/fs/cgroup/memory`. The following files were readable:

- `memory.usage_in_bytes`: 63,221,760 bytes at probe time;
- `memory.limit_in_bytes`: 536,870,912 bytes, exactly the requested 512 MiB;
- `cgroup.procs`: PIDs 1 and 2.

The directory did **not** contain `memory.max_usage_in_bytes`. It also did not
contain any cgroup-v2 `memory.peak` interface. This proves that the current and
hard-limit interfaces are available in this CPU runtime while the kernel
lifecycle maximum required by the closure contract is not exposed.

The redacted environment inventory found documented Modal identity and
placement variables plus `MODAL_CONTAINER_ARGUMENTS_PATH`, but no variable for
memory usage, maximum usage, or cgroup path. Variable values were emitted only
for the explicit non-secret Modal allowlist; two sensitive names and all their
values were suppressed. A mounted `/run/modal.sock` is an internal runtime
interface with no documented maximum-memory semantics, so it is not accepted
as evidence.

The local ignored evidence is under
`artifacts/modal-runtime-probe-20261212/`:

- `modal-runtime-probe.log`: complete Modal invocation and structured output;
- `modal-runtime-capabilities.json`: extracted redacted evidence.

This CPU result does not prove that GPU workers have an identical cgroup
layout. It does corroborate the excluded GPU preflight's failure mode. It does
not justify substituting current usage, the configured hard limit, process RSS,
or provider p99 for a measured maximum.

## Explicit memory-contract revision

After reviewing whether a measured peak is necessary for the bounded retention
claim versus complete Topology 2 closure, the memory acceptance contract was
explicitly revised. Contract schema 2 requests and hard-limits the closure
Function to exactly 45,056 MiB (44 GiB). A counted lifecycle must attest that
limit before pressure and then complete all 29 requests in one container task,
with clean App stop, no watchdog, zero request errors, zero vLLM allocation
failures, and no OOM termination.

Cgroup peak and process-tree RSS are collected when available but no longer
determine validity or outcome. Modal provider memory statistics remain RCA and
cost diagnostics. The valid statement is now “the fixed workload completed
under an enforced 44 GiB ceiling”; it is not a claim about an observed peak.
No GPU lifecycle was started as part of this contract change.

## Revised-contract deployment preflight

Commit `62f3326daddb6619a8d070e71b05d85c8bc17bc8` was deployed without
invoking an endpoint. Before deployment, every prior App with description
`llmd-agentic-topology1` was stopped with zero tasks. Modal registered fresh
App `ap-gBwWkq3dCA5JBoAXjDgfoD` and closure Function
`fu-XFOvd0b6a1jNn2VbYqskCA` against Modal image
`im-USoD5IrNX4F4hnenNJSg3l`.

Captured Function metadata attests:

- Function name `serve_topology1_offload_24g`;
- one NVIDIA L4;
- `memory_mib: 45056`, the exact 44 GiB revised request/limit;
- 600-second Function timeout;
- maximum one container and no minimum or buffer containers;
- authenticated web endpoint;
- pinned read-only model Volume;
- no attached application Secrets.

The repository deployment validator returned `status: passed` with an empty
error list. App state captured after validation remained `deployed` with
`tasks: 0`. No log-follow, warm-up, health request, completion request, or
other endpoint invocation occurred, so this step did not allocate an L4. The
first authenticated warm-up remains the explicit paid-compute boundary.

Ignored local evidence is retained under
`artifacts/modal-kv-tier-deployment-preflight-20261212/`:

- `modal-deploy.log`;
- `modal-function-info.json`;
- `deployment-preflight.json`;
- App-state JSON before and after validation.

## Modal KV-tier revised-contract lifecycle 1 (valid pass)

On 2026-12-12 in Toronto, commit
`e207e8220052d04ffcd243f885b45abe4ed46ebc` ran the first counted lifecycle
of contract schema 2. The command was:

```bash
cd experiments/agentic-topology2-poc
PYTHONPATH=. uvx --from 'modal==1.7.0' python -m poc.modal_proxy_run \
  --arm cpu-offload-tier-validation \
  --lifecycle-index 1 \
  --endpoint https://tryambak2019--llmd-agentic-topology1-serve-topology1-off-8852f2.us-east.modal.run/v1/completions \
  --output-dir artifacts/modal-kv-tier-validation-1-schema2-20261212
```

The disposable proxy token existed only in the wrapper process environment,
was scoped to workspace `main`, and was deleted in `finally`. A post-run Modal
query found zero remaining proxy tokens whose names begin with `llmd-kv-`.

The deployment and runtime evidence agreed on these immutable identities and
limits:

| Property | Recorded value |
| --- | --- |
| Modal App | `ap-gBwWkq3dCA5JBoAXjDgfoD` |
| Modal Function | `fu-XFOvd0b6a1jNn2VbYqskCA` |
| Modal task/container | `ta-01M9PEFMRWN3V82KN2249ZEJBR` |
| GPU | one NVIDIA L4, UUID `GPU-cd309e34-59ea-0b60-8bb6-0e88997ad760` |
| Runtime image | `ghcr.io/tryambak2019/llm-d-agentic-topology2-modal@sha256:077ddd9f5f8291de68332a6a5a71381e7d002e92a135ef35ab18e422d7c06f03` |
| Model revision | `Qwen/Qwen3-1.7B@70d244cc86ccca08cf5af4e1e306ecf908b1ad5e` |
| vLLM | `0.31.0` |
| CPU KV tier | 25,769,803,776 bytes, exactly 24 GiB |
| Modal memory request/limit | 47,244,640,256 bytes, exactly 44 GiB |
| Function timeout/watchdog | 600 seconds |

The authenticated warmup returned HTTP 200 after 224.041680 seconds, including
cold start. Runtime preflight passed before the study. The 29-request study
then completed in 44.314694 seconds in one task: four seed requests, twenty
unique pressure requests at concurrency two, one unique negative control, and
four ordered replays. All 29 requests reconciled and none failed. Server usage
reported 8,191 tokens for each seed and replay, and 8,192 or 8,193 tokens for
each pressure request, satisfying the individual-token-count contract.

| Phase | Requests | Latency range (seconds) | TTFT range (seconds) |
| --- | ---: | ---: | ---: |
| Seed | 4 | 1.006764–1.740476 | 1.006255–1.740015 |
| Pressure | 20 | 0.838467–1.624944 | 0.837847–1.624659 |
| Unique negative control | 1 | 0.902879 | 0.880421 |
| Replay | 4 | 0.863775–0.901988 | 0.302402–0.331657 |

Immediately before replay, the connector store-byte delta was exactly
23,458,742,272 expected bytes and its cumulative store-path time was
1.819863522 seconds. Store-path time is a connector diagnostic, not request
latency. The negative control produced zero external hits, zero load bytes,
and zero load time.

Every replay was classified `complete`. Each independently produced exactly
8,128 external-hit tokens and 932,184,064 load bytes. Per-replay connector
load times were 0.085808228, 0.085897949, 0.085817505, and 0.086046402
seconds, for 0.343570084 seconds cumulative load time. This exact equality,
rather than a latency inference, is the retention evidence.

All fifteen validity checks and all ten outcome checks passed. In particular:

- the workload completed under the attested 44 GiB hard memory limit;
- allocation failures and request errors were both zero;
- no OOM termination or watchdog event was observed;
- 47 metric samples contained zero errors, with a maximum observed gap of
  1.025816 seconds;
- one Function ID, one task ID, and the expected replay order `1,2,3,4` were
  recorded;
- cleanup stopped the App successfully, and an independent post-run query
  confirmed state `stopped` with zero tasks at 20:02:16 Toronto time.

Modal does not expose the kernel cgroup lifecycle peak in this runtime, so
`cgroup_memory_peak_bytes` is null as expected under schema 2. The sampled
process-tree peak RSS was 38,104,584,192 bytes; it is diagnostic only and is
not substituted for a cgroup peak. Successful completion under the enforced
44 GiB hard limit is the memory acceptance evidence.

The conservative allocation-trigger-to-App-stop GPU upper bound was 273
seconds. At the frozen rates, the harness estimates $0.056238 of L4 cost and
$0.026667 of memory cost, or $0.082905 excluding CPU. These are conservative
immediate estimates rather than a final Modal invoice. They pass the 600
GPU-second and $0.135 L4 per-lifecycle caps.

The report records `lifecycle_valid: true` and `lifecycle_passed: true`, with
empty invalid and stop-reason lists. Local ignored evidence is retained under
`artifacts/modal-kv-tier-validation-1-schema2-20261212/`, including the frozen
config, deployment and runtime preflights, request-level JSONL, one-second
metrics, provider calls/stats/metrics, logs, GPU window, study result, and
machine-readable final report.

This is one of the two required independent repetitions. It is strong evidence
for the bounded retention claim, but it does not close that claim alone. The
remaining closure action is one explicitly authorized, fresh Modal
App/container lifecycle using `--lifecycle-index 2`; the harness will rotate
the replay order to `4,3,2,1`. It must independently be valid and pass without
contract drift. No lifecycle 2 or automatic retry was started here.

# Topology 2 bounded integrated actor-control validation results

Date: 2026-12-16 UTC (run started 2026-12-15 America/Toronto)

## Executive result

The bounded integrated Topology 2 GPU lifecycle passed its technical
acceptance contract. A real Qwen3 model on one NVIDIA L4 selected a state tool,
the tool executed once on the dedicated Agent Substrate actor, the durable
result returned to continuation inference, and the turn completed. Router
signals 1–4 traversed the real mutually authenticated control path and caused
Substrate-owned suspend/resume actions. Cleanup stopped the provider app and
left zero GPU containers.

The original harness process exited nonzero only because the runtime-identity
validator counted one readiness event from two byte-identical overlapping log
snapshots. The original report was preserved at run time, but as of 2026-12-17
no current copy has been verified. Commit `41f8d399` fixed the collector logic
and added positive and negative regression cases. The recorded results state
that the unchanged logs passed offline revalidation at the time. No second GPU
allocation was used.

## First-principles acceptance

The validation decision uses observable consequences rather than component
presence:

| Requirement | Status | Evidence or limitation |
| --- | --- | --- |
| Real cross-plane transport | Passed | Two real inference requests traversed the deployed bridge/router path and reached the real Substrate API. |
| Signals 1–4 | Passed with limitation | Seven records covered wait, saturation, tool-start, and turn-end; the control-plane records lacked the workload correlation digest. |
| Actor policy control | Passed | A measured wait suspended the actor and tool start resumed it. |
| Router workload identity and mTLS | Passed | Every selected signal used the authorized SPIFFE principal and had no control error; the pre-GPU gate rejected spoof-only identity. |
| Zero-GPU integration gate | Passed | Every declared CPU-only acceptance check passed immediately before provider allocation. |
| GPU lifecycle | Passed after revalidation | Tool selection, one durable actor effect, continuation, bounds, and cleanup passed; a collector-only defect made the original process exit nonzero. |
| End-to-end signal correlation | Not validated | Association relied on actor UID and the bounded capture window rather than a correlation field in each control-plane record. |
| Real session-directed KV control | Not exercised | A deterministic protocol model exercised demote, prefetch, and release operations, and separate runs established retention/prefetch feasibility; the integrated lifecycle did not exercise a real session-addressed KV controller. |
| Integrated raw-evidence availability | Unavailable for independent review | As of 2026-12-17, the original run path is documented, but no local or archived copy of the raw bundle has been verified. |

## Assumptions

- The dedicated actor and the one-EPP local cluster are the intended bounded
  qualification targets.
- Actor UID plus the bounded capture window associates control-plane records
  with this run. The workload correlation digest is not yet copied into the
  control-plane signal payload.
- A byte-identical provider log line, including its timestamp, function ID, and
  container ID prefix, represents one event when it occurs in overlapping
  follow and tail snapshots. Different prefixes remain distinct events.
- Post-run revalidation is acceptable for a collector-only defect because the
  workload, signal, identity source logs, image digests, and cleanup evidence
  are unchanged. A process-level certification rule may instead require a new
  authorized run with the patched harness.
- One bounded lifecycle validates the mechanism for the stated scope, not
  production reliability, capacity, or latency percentiles.

## Source and image provenance

| Component | Qualified source | Immutable runtime |
| --- | --- | --- |
| llm-d harness at run time | `a436fd4d6f33cd368698d03996355efcd0fab268` | Validator fix: `41f8d3999a5a5b27d394e24ac012766d61936e1c` |
| llm-d-router | `cba7f4ff38ad858b13373d57bc1a6238a95936bf` | `llm-d-router-epp-topology2@sha256:6dff0f7c339765abd97e158830d76f92409a80d3a775120822bc1883c9a127bb` |
| Agent Substrate | `56ef647b01c95e155a6e15bf8f68b27d3be9925f` | `substrate-topology2/ateapi@sha256:22ba58cbd72953fe932ac4ce6a7a1d20bc3f1fc9637ef22963db5d4447b5bbe8` |
| Tool actor | Template `topology2-df8595e5a85d4965` | `llm-d-agentic-topology2-actor@sha256:df8595e5a85d49652ad0b02118de4b3fbbbddee92b8bb8522b3a79e01230df5f` |
| Modal inference | Qwen/Qwen3-1.7B revision `70d244cc86ccca08cf5af4e1e306ecf908b1ad5e` | `llm-d-agentic-topology2-gpu-runtime@sha256:5e4b61551a0a9e5050470d39af73112fa597bdcaa0094a5e46f9452b1579ad32` |
| Inference bridge | llm-d harness build | `llm-d-agentic-topology2-gpu-bridge@sha256:483a82e9be67bf1e790fac4a128772b0dbd9f68212c94d30c66504456ef2dd83` |

The validator-fix commit passed the GitHub
[staged build](https://github.com/tryambak2019/llm-d/actions/runs/49685485705)
and [GPU harness image](https://github.com/tryambak2019/llm-d/actions/runs/49685485757)
workflows. The router image passed its
[multi-architecture workflow](https://github.com/tryambak2019/llm-d-router/actions/runs/49682488662).

## Deployment and bounds

| Property | Declared | Observed |
| --- | ---: | ---: |
| GPU | 1 NVIDIA L4 | One L4 function |
| Maximum containers | 1 | One function and one container identity |
| CPU | 8 physical cores requested/limited | Deployment check passed |
| Memory | 45,056 MiB requested/limited | Deployment check passed |
| Scale-to-zero | Minimum 0, buffer 0 | Zero tasks before request |
| Maximum requests | 3 | 2 bridge requests |
| GPU watchdog | 240 seconds | 161-second conservative window |
| Declared L4 exposure | At most $0.055 | Bound passed; provider exports were collected at run time |

The authenticated endpoint had no attached secrets. The disposable proxy token
was created for the run, deleted in `finally`, and independently verified
absent afterward. Token IDs, token secrets, response text, and raw credentials
were not written to the shareable evidence.

## Workload result

| Check | Status | Evidence |
| --- | --- | --- |
| Model produced a tool call | Passed | `state_put` selected. |
| Tool call validation | Passed | The selected call satisfied the strict tool schema. |
| Dedicated real actor dispatch | Passed | The call targeted the configured actor UID. |
| Exactly one durable actor effect | Passed | One state mutation was recorded. |
| Tool result returned | Passed | The durable actor result returned to the external loop. |
| Continuation inference | Passed | The result was submitted and the turn completed. |
| Durable history | Passed | Four entries were retained. |
| Request bound | Passed | 2 requests observed; maximum 3. |

The report intentionally stores SHA-256 bindings for the correlation and tool
call identifiers rather than their raw values. It records neither model
response text nor actor credentials.

## Timing and inference metrics

| Measurement | Value |
| --- | ---: |
| Tool-selection request, including cold start | 140.007233 s |
| Continuation request | 4.413392 s |
| Non-inference lifecycle time | 1.323893 s |
| Complete workload lifecycle | 145.744518 s |
| Bridge request elapsed, minimum | 4,394 ms |
| Bridge request elapsed, maximum | 137,429 ms |
| vLLM successful requests | 2 |
| Prompt tokens | 451 |
| Generated tokens | 166 |
| vLLM preemptions | 0 |
| Maximum running requests | 1 |
| Maximum waiting requests | 1 |

Ten structured vLLM metric samples covered request count, TTFT, end-to-end
latency, queue time, prompt/generation tokens, running/waiting requests, and
preemptions. Provider calls, stats, GPU metrics, and billing snapshots were
also collected. Values describe this cold-start-inclusive run only.

## Cross-plane signals and actor decisions

All seven selected records carried the expected SPIFFE principal and no
control-plane error.

| Observed signal | Count | Material decision |
| --- | ---: | --- |
| `session_waits` | 2 | `suspend`, reason `model_wait`, on the qualifying wait |
| `inference_pool_saturation` | 2 | Observation recorded; no actor action required |
| `tool_call_started` | 1 | `resume`, reason `tool_call` |
| `turn_ended` | 2 | `none`, reason `natural` |

This proves the signal-to-policy-to-actor-control path. It does not prove
signals 5–7 or directed KV movement. The control-plane records do not yet carry
the inference correlation digest; association relies on actor UID and the
bounded run window.

## Runtime identity, diagnostics, and cleanup

The corrected validator found exactly one distinct readiness event and verified
the pinned runtime image, model revision, inference-only process boundary, one
function, and one container. The bridge had one pod and zero restarts. The
recorded results state that router metrics, Kubernetes snapshots and events,
provider logs, vLLM logs, and provider exports were collected for RCA at run
time. No current copy of the integrated raw bundle has been verified.

Cleanup passed all checks:

- provider app stopped;
- zero GPU containers remained;
- Kubernetes bridge deployment and authentication secret were deleted;
- the deterministic CPU inference simulator was restored; and
- disposable proxy-token deletion was verified.

## Harness false-negative audit

The first runtime validator concatenated `modal.local.log` and
`modal-tail.local.log`. Those files were byte-identical final snapshots and
each contained the same single `topology2_gpu_inference_ready` line. Counting
records after concatenation produced two and failed `one_ready_event`, although
there was one timestamped function/container event.

The fix deduplicates exact provider log lines before counting readiness events.
Regression coverage proves both sides of the rule:

- the same line in overlapping snapshots counts once; and
- a second line with a different timestamp remains a second event and fails.

The recorded results state that after the fix, 23 targeted pre-GPU and
GPU-harness tests passed, the unchanged run logs passed all six
runtime-identity checks during offline revalidation, and both post-fix GitHub
workflows passed. At run time, the original `runtime-identity.json`,
`run-state.json`, and RCA report were preserved without rewrite, and the
corrected result was written separately as
`runtime-identity.revalidated.json`. As of 2026-12-17, no current copy of these
integrated artifacts has been verified.

## Local evidence map

Raw and security-reduced evidence was intentionally excluded from Git. The
original run recorded the qualification bundle at:

```text
experiments/agentic-topology2-poc/artifacts/
  topology2-gpu-authorized-20261215-retry13/
    authorization-report.json
    deployment-report.json
    workload-report.json
    signal-report.json
    signals.local.jsonl
    runtime-identity.json
    runtime-identity.revalidated.json
    metrics-report.json
    diagnostics-report.json
    cleanup-report.json
    gpu-window.json
    provider-collection.json
    proxy-token-lifecycle.local.json
    raw-manifest.json
    rca-report.json
    run-state.json
    modal.local.log
    modal-tail.local.log
    bridge.local.log
    topology2-gpu-loop.local.sqlite
    publishable/
```

As of 2026-12-17, the directory is not present in the current worktrees, known
local archive locations, or temporary storage, and no archival location has
been verified. The original `publishable/` bundle and
`runtime-identity.revalidated.json` are therefore unavailable for independent
inspection. The bundle must be restored before the integrated measurements can
be recalculated from raw data. If restored, raw logs, SQLite state, Kubernetes
snapshots, and provider exports require a separate security review before
publication.

## Supported and unsupported conclusions

Supported by the recorded run result: one bounded integrated GPU lifecycle
demonstrated real inference, real router observation, authenticated
Router-to-Substrate transport, real single-actor control, durable tool
execution, continuation, metrics, and cleanup. The absent raw bundle prevents
independent recalculation of those integrated measurements.

Not supported: production latency percentiles, throughput/capacity sizing,
multi-EPP durability, complete crash/loss/reorder safety, all seven proposed
signals, or session-directed KV demote/prefetch/release.

# Topology 2 KV-tier preflight audit

Date: 2026-12-12 (America/Toronto)

## Decision

Do not begin a counted 29-request lifecycle until the deployment and one-request
runtime preflights pass. The preflights intentionally spend at most one warm-up
request: deployment identity is checked before GPU allocation, and the warm-up
then proves runtime identity, sampler health, external-hit telemetry, and the
CPU-offload usage gauge. Operation-backed store/load series are validated only
after their corresponding workload phases. A mismatch stops the Modal App
before seed or pressure traffic.

The unavailable `memory.peak` gate was explicitly revised after the CPU runtime
probe. Readiness still depends on local verification of the exact 44 GiB
request/hard-limit configuration and all non-memory evidence gates; this audit
does not itself authorize a paid lifecycle.

## Primary-source verification

| Contract fact | Verification and consequence |
| --- | --- |
| Modal memory units and limit | Modal documents integer memory as a request and a `(request, limit)` tuple as a hard limit. The revised closure Function uses `(45056, 45056)`: an exact 44 GiB request and ceiling. <https://modal.com/docs/guide/resources> |
| Modal L4 and resource prices | The current pricing page lists L4 at $0.000206/s, memory at $0.00000222/GiB/s, and CPU at $0.0000131/physical-core/s. The frozen per-lifecycle L4 cap still covers 600 seconds: $0.1236 < $0.135. <https://modal.com/pricing> |
| Billable interval | Modal bills application load, input processing, and the configured idle window. The harness therefore measures from the request that can allocate the GPU through successful `modal app stop`; study elapsed time alone is insufficient. <https://modal.com/pricing> |
| Timeout accuracy | Modal says Function timeouts can run several seconds long and exclude scheduling. The 24 GiB Function is set to 600 seconds, but a separate local watchdog also issues `modal app stop` at the frozen ceiling; a watchdog trigger invalidates the lifecycle. <https://modal.com/docs/guide/timeouts> |
| Function identity and observability | Modal's Function CLI accepts an immutable Function object ID for calls, stats, and metrics. The harness captures that ID before allocation and uses it for post-stop exports; logs retain Function and container IDs. <https://modal.com/docs/cli/latest/function> |
| Provider-stat limitations | Modal describes stats/metrics as best-effort and potentially delayed. They are RCA and billing-reconciliation evidence, not the causal validity source. <https://modal.com/docs/guide/programmatic-observability> |
| OffloadingConnector configuration | vLLM documents `OffloadingConnector`, `kv_both`, total `cpu_bytes_to_use`, and an offloaded `block_size`; 64 tokens is supported and is a multiple of the default GPU block. <https://docs.vllm.ai/en/latest/features/kv_offloading_usage/> |
| Counter semantics | llm-d documents external hit tokens, store/load bytes, transfer times, allocation failures, and the fact that the CPU usage gauge is transfer pressure rather than resident occupancy. The report uses counters, not the usage gauge, for conservation. <https://llm-d.ai/docs/0.10/operations/observability/metrics> |
| Pinned vLLM implementation | The locally available upstream `v0.31.0` tag defines the flat Prometheus counters used by the harness and their `_total` exposition names. Its labeled series bind on observation, so absence before the corresponding operation is semantic zero rather than a preflight failure. Positive store/load phases must still emit exact deltas. |
| Image-to-release binding | Registry inspection of both the upstream base digest and final signed GPU digest returns `ai.vllm.image.tag=vllm/vllm-openai:v0.31.0` and upstream revision `db9527a...`, matching the v0.31.0 release. No image layer pull or GPU execution was required. |
| Model revision | Hugging Face exposes the exact verified revision `70d244cc...`; its config has 28 layers, 8 KV heads, head dimension 128, and bfloat16. <https://huggingface.co/Qwen/Qwen3-1.7B/tree/70d244cc86ccca08cf5af4e1e306ecf908b1ad5e> |
| Memory peak | Linux defines cgroup v2 `memory.peak` as the maximum cgroup-and-descendant usage since cgroup creation/reset. It is authoritative over sampled process RSS. <https://www.kernel.org/doc/html/latest/admin-guide/cgroup-v2.html> |
| NVIDIA samples | NVIDIA documents query-mode GPU utilization, framebuffer memory, power, UUID, name, and driver fields. These are retained for RCA and do not replace vLLM counters. <https://docs.nvidia.com/deploy/nvidia-smi/> |

## First-principles derivations

The pinned model's unquantized KV bytes per token are:

```text
28 layers × 2 (K and V) × 8 KV heads × 128 head dimension × 2 bytes (bf16)
= 114,688 bytes/token
```

At 64 tokens per offload chunk:

```text
64 × 114,688 = 7,340,032 bytes/chunk
floor(24 GiB / 7,340,032) = 3,510 chunks
```

Even at the contract's +5% prompt-token tolerance, the 25 unique pre-replay
requests require at most 25 × 134 = 3,350 complete 64-token chunks by the
prompt-token calculation, leaving 160 chunks (about 1.10 GiB) of nominal tier
headroom. The live gate still requires exact observed store-byte conservation,
because allocator alignment, completion-tail behavior, and implementation
details must not be inferred from this capacity calculation.

At the full 1,200-second aggregate ceiling, current list-price GPU plus requested
memory is approximately $0.364416 before CPU. This leaves $0.035584 under
the $0.40 total-Modal cap. Consequently, lifecycle 2 requires explicit review
of lifecycle 1's retained Modal CPU/resource data; the time cap alone does not
guarantee the total-cost cap.

## Evidence and failure classification

The harness now records enough information to distinguish:

- wrong URL/function, resource declaration, or image before pressure;
- image import/startup and model-volume failures;
- vLLM version/configuration drift or a missing operation-counter pipeline;
- request/transport errors and server-reported token counts;
- counter reset, missing brackets, telemetry gaps, or collection errors;
- exact store, control-miss, replay-hit, load-byte, and transfer-time outcomes;
- allocation failures as a bracketed counter delta rather than an unscoped
  absolute value;
- enforced cgroup limit plus optional peak, process-tree RSS, and NVIDIA framebuffer diagnostics;
- Function, container, App, model, image, driver, and package identities;
- client workload time versus conservative GPU allocation-to-stop time;
- provider CPU, memory, GPU, call, and container diagnostics.

## Residual assumptions

1. Modal Function metadata contains the documented HTTP/resource fields. This
   is checked live before GPU allocation and is not assumed to pass.
2. Modal and container wall clocks are close enough for one-second request
   brackets. Missing or >2.5-second brackets invalidate the lifecycle.
3. Provider billing data may arrive after cleanup. A delayed cost reconciliation
   does not require repeating a scientifically valid retention run, but it can
   block lifecycle 2 or invalidate compliance with the spending contract.
4. Two passes support only the frozen L4/model/image/workload statement; they
   are not production capacity, p95/p99, or cross-model evidence.
5. Memory acceptance is complete execution under the attested exact 44 GiB hard
   limit in one task with clean stop and no OOM indication. Linux peak, process
   RSS, and provider percentiles are retained only as diagnostics.

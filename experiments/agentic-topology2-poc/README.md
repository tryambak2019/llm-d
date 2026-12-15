# Agentic Topology 2 PoC

For a one-page view of the demonstrated bounded mechanisms and the remaining
seven-signal protocol work, see [REVIEW.md](REVIEW.md).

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
2. **Causal gate:** typed scripted inference emits a tool call, the external
   loop validates and dispatches it, and a second inference request consumes the
   durable result. This stage proves the missing control-flow edge without
   claiming that the scripted producer is an LLM.
3. **Substrate gate:** the same workload runs through five real suspended actors
   and measures authoritative lifecycle transitions.
4. **Native Responses protocol gate:** native `/v1/responses` `function_call`
   and `function_call_output` objects drive the five real actors. The local
   provider is an explicit synthetic protocol fixture, not a model.
5. **Conditional live inference:** after the local gates pass, the external
   loop may use the existing authenticated Envoy -> llm-d EPP -> vLLM Modal
   route. Modal is never launched by GitHub Actions.

## Run the protocol gate

The HTTP tests bind temporary localhost ports.

```bash
cd experiments/agentic-topology2-poc
PYTHONPATH=. python3 -m unittest discover -s tests -v
PYTHONPATH=. python3 -m poc.protocol_gate \
  --output-dir artifacts/protocol-gate
PYTHONPATH=. python3 -m poc.causal_gate \
  --output-dir artifacts/causal-gate
```

The gate JSON files contain the assertions and each `events.jsonl` contains the
shared event vocabulary. The outputs explicitly label deterministic protocol
evidence rather than Substrate or LLM evidence.

`REPRODUCIBILITY.md` pins the source revisions, separates unchanged upstream
capabilities from harness additions, and identifies the remaining component
changes. That separation is the claim boundary for proposed pull requests.

## Durable effect model

Each tool operation is keyed by tenant, session, session epoch, turn, tool call,
and actor generation. SQLite uses WAL mode, `synchronous=FULL`, and one
transaction for the state mutation and replayable result. A duplicate with the
same arguments returns the committed result. Reusing the key with different
arguments is a conflict.

The PoC supports `state_put` and `state_get`. It does not claim exactly-once
execution for arbitrary shell commands.

## Staged GitHub build

`.github/workflows/agentic-topology2-staged.yaml` has independent resumable
jobs:

1. Run protocol tests and upload deterministic evidence.
2. Build, attest, sign, and cache the small Linux/AMD64 tool-actor image.
3. Build the much larger CPU and GPU Modal inference runtimes only when a
   manual dispatch sets `build_modal_runtime=true`.

The actor, CPU Modal, and GPU Modal images use separate registry caches.
Ordinary source changes therefore do not rebuild or pull either inference
runtime. The CPU and GPU leaves pin separate vLLM 0.31.0 bases while sharing
the same EPP, Envoy, and configuration inputs. The workflow signs both image
digests and emits one manifest that records their source revision, build target,
and vLLM base. The existing immutable Topology 1 GPU runtime remains reusable
when its router, EPP, Envoy, vLLM, and model inputs are unchanged.

The actor-image job is additionally change-filtered to the Dockerfile and the
three Python files copied into that image. Harness, evidence, documentation,
and Modal-control changes still run protocol tests but skip the actor build.

No workflow allocates Modal CPU or GPU. A later local command must explicitly
import an immutable image digest and start Modal.

## Run the real Substrate gate

The causal Substrate gate uses deterministic typed inference to drive the same
model-tool-model turn through five existing real actors. It injects one lost
reply and one external-loop restart after the durable result but before
continuation:

```bash
export ATE_CLI=/path/to/kubectl-ate
scripts/run-substrate-causal.sh
```

Each actor must begin suspended, wake only after its tool call validates,
commit one effect, suspend before continuation, and finish suspended. The gate
captures application events, actor container effect events, authoritative
Substrate lifecycle logs, durable turn/history state, operation-count deltas,
and negative controls. It uses no LLM or GPU.

The original paired lifecycle comparison remains available for the selective
wake versus always-on worker-time comparison:

Validate the native Responses wire contract through those same actors without
starting a model or GPU:

```bash
export ATE_CLI=/path/to/kubectl-ate
scripts/run-native-substrate.sh
```

This gate accepts only provider-structured tool calls; it does not parse JSON
from model text. It persists the provider response ID beside the durable turn,
then supplies it as `previous_response_id` with a `function_call_output` after
tool completion. The generated transcript identifies its provider as a
synthetic protocol fixture, so a pass establishes adapter and orchestration
compatibility but not model tool-selection behavior.

Before any paid live attempt, generate the machine-readable offline capability
report from the pinned local vLLM checkout:

```bash
export VLLM_SOURCE_ROOT=/path/to/vllm
export TOPOLOGY2_PREFLIGHT_REPORT="$PWD/artifacts/native-capability-preflight.json"
export TOPOLOGY2_INTEGRATED_PREFLIGHT_REPORT="$PWD/artifacts/integrated-pre-gpu-report.json"
scripts/run-native-capability-preflight.sh
```

Build the pinned local Substrate CLI once into the ignored experiment-local
directory:

```bash
mkdir -p .local/bin
go -C /path/to/substrate build -o "$PWD/.local/bin/kubectl-ate" ./cmd/kubectl-ate
```

The preflight reads source and contracts only. It verifies the native Responses
route, required and named tool-choice support, continuation storage, Qwen3 and
Hermes parsers, the non-thinking sampling contract, immutable runtime identity,
single-container topology, and proxy-auth requirement without contacting an
endpoint or allocating a GPU. The live runner is a separate entry point; the
fixture runner remains GPU-free and unchanged:

```bash
# Set only after explicit per-run approval:
export TOPOLOGY2_GPU_RUN_AUTHORIZED='one-live-native-lifecycle'
PYTHONPATH=. uvx --from 'modal==1.7.0' python -m poc.modal_proxy_run \
  --arm live-native \
  --preflight-report "$TOPOLOGY2_PREFLIGHT_REPORT" \
  --integrated-preflight-report "$TOPOLOGY2_INTEGRATED_PREFLIGHT_REPORT" \
  --output-dir "$PWD/artifacts/live-native-bounded-$(date -u +%Y%m%d-%H%M%S)"
```

The bounded command refuses a missing explicit authorization, a failed or
contract-mismatched preflight, unsafe endpoint forms, and missing local proxy
credentials. Before its first Modal CLI call, it verifies that the local
`kubectl-ate` binary and Substrate checkout have the pinned revision, the
Kubernetes context and API server are reachable, and all five named actors have
UIDs and are suspended. It then runs the complete native fixture through the
five actors, retains its verbose output only under ignored artifacts, and
verifies that all actors returned to suspended. A failed local prerequisite or
fixture therefore exits before Modal deployment. The wrapper creates a
disposable main-scoped proxy token in
memory and deletes it during unconditional cleanup. It deploys and attests a
fresh zero-task Function, starts a
600-second independent stop watchdog, and runs one model-selection canary. The
dedicated native Function has a 900-second Function timeout so the local
watchdog remains the tighter lifecycle bound. Each run uses a unique App name;
the final report rejects evidence containing more than one Function or
container identity, including a provider-side container replacement. The
five-actor causal workload starts only after the canary offers only the strict
`state_put` schema, forces that named tool choice, disables Qwen3 thinking, and
returns the exact call. Native calls use a 256-token output budget and the
pinned Qwen3 sampling settings in `modal-config.json`. Canary failures include
a fixed, sanitized validation category without exception messages or
model-authored text. HTTP failures additionally retain the status, class, and
response-body digest in the maintainer report. The ignored, mode-0600
`native-model-canary-http-error.local.json` retains the server/proxy reason,
response body, and non-credential response headers for local RCA; the runner
never prints or publishes that file. An exit trap stops the exact App identity
and verifies zero tasks and zero running containers. There is no
application-level retry.

The endpoint origin is read from the fresh Function metadata and exported only
inside the bounded runner process; it is not copied into a tracked file.
The HTTP client follows Modal's `303` completion redirect as a `GET`, preserves
the proxy-auth headers, and does not repeat the inference `POST`.

Endpoint and credential values remain local and are not written to its JSON
reports. The live path omits final model text from the maintainer-facing report;
its sanitizer defensively replaces any supplied output with a digest and byte
count. Raw run artifacts remain ignored and local. The lower-level
`run-live-native-substrate.sh` command is owned by the bounded controller and
does not deploy, watchdog, or stop the inference App by itself.

Resolve the completed GitHub actor build without waiting in a terminal:

```bash
scripts/github-image.sh status
export TOPOLOGY2_ACTOR_IMAGE="$(scripts/github-image.sh resolve)"
scripts/deploy-substrate.sh
scripts/run-substrate.sh
```

The deployment is content-addressed. The image digest selects an immutable
actor template, so rerunning the same stage reuses the template, actors, worker
pool, and image layers. If the digest changes while fixed actor names still
refer to an older template, deployment stops instead of silently mixing code
versions; use a new `TOPOLOGY2_ACTOR_PREFIX` or deliberately replace them.

The default template selector recycles the existing Topology 1 WorkerPool with
label `workload=agentic-lifecycle-poc`; this avoids scheduling another five
worker pods. Set `TOPOLOGY2_WORKER_LABEL` to reuse another compatible pool. For
an isolated cluster, set `TOPOLOGY2_CREATE_WORKER_POOL=1` to create the bundled
pool. GitHub publishes one manifest digest containing AMD64 and ARM64 images,
so the same immutable reference works for Modal/Linux AMD64 and local ARM64
Substrate workers.

When creating an isolated pool, also set `SUBSTRATE_WORKER_IMAGE` to its
digest-pinned worker image.

The actor gets its name, atespace, and server-generated UID from a read-only
SystemInfo volume and stores its SQLite database on a `durableDir`. It has no
inference URL, model client, or credentials. With no EgressPolicy, network
egress remains default-deny.

`comparison.json` rejects a selective-wake trial if any lifecycle transition
appears between trial start and completion of external inference/history. It
also requires every actor to run, finish suspended, replay a duplicate without
a second effect, and recover state after a suspend/resume.

## Conditional Modal stage

The real Substrate gate defaults to deterministic external inference and never
contacts Modal. Only after it passes should a live run be requested:

```bash
# Confirm the redacted contract before contacting Modal.
scripts/modal-runtime.sh config

# Explicit commands: stage is CPU-backed and cached; deploy does not start GPU
# compute until the authenticated endpoint receives a request.
scripts/modal-runtime.sh stage
scripts/modal-runtime.sh deploy

export TOPOLOGY2_INFERENCE_URL='<private endpoint>/v1/completions'
export MODAL_KEY='<proxy key>'
export MODAL_SECRET='<proxy secret>'
scripts/modal-runtime.sh preflight
scripts/modal-runtime.sh run-live
```

By default, `modal-runtime.sh` reuses the proven digest-pinned Topology 1 image
and persistent model volume. It therefore does not request a new heavy GitHub
build. A new runtime is built only by manually dispatching the workflow with
`build_modal_runtime=true`, after which its immutable digest can be supplied as
`TOPOLOGY2_MODAL_IMAGE`. Modal Functions use `min_containers=0`, and no Modal
command is called by GitHub Actions or the deterministic Substrate stage.

The same dispatch also publishes a separately pinned CPU runtime. Deploying it
does not start an inference container:

```bash
export TOPOLOGY2_MODAL_IMAGE='ghcr.io/.../modal@sha256:...'
export TOPOLOGY2_MODAL_CPU_IMAGE='ghcr.io/.../modal-cpu@sha256:...'
scripts/modal-runtime.sh deploy-cpu
```

The CPU endpoint requests eight physical cores and 48 GiB of memory, uses the
same model volume and native tool parser, and omits GPU-only telemetry. CPU
inference is an optional functional gate, not a prerequisite or substitute for
the pinned L4 result.

The contract in `modal-config.json` is consumed by both the Modal server and
the client preflight. It pins the runtime image, model revision, L4 GPU,
single-container limit, scale-to-zero settings, timeouts, temperature, token
cap, and five-actor trial size. `run-live` creates a timestamped evidence
directory containing the redacted contract, client event stream, Substrate
lifecycle events, comparison, and timestamped Modal logs. The server streams
vLLM, EPP, and Envoy process output into Modal logs for RCA. Neither endpoint
credentials nor the endpoint URL are written to evidence; only its host and
path appear in the redacted contract.

Before either comparison arm, `run-live` records one authenticated warm-up
completion. This assigns Modal cold start to neither arm. After capturing the
live and tail logs, it stops the Modal app by default on success or failure;
set `TOPOLOGY2_STOP_MODAL_AFTER_RUN=0` only when deliberately retaining the
deployment.

## Opt-in performance study

`performance-config.json` defines a separate, cost-bounded study. It does not
change the P0 contract. The study enables vLLM's sampled KV-residency and MFU
metrics, records one-second vLLM and `nvidia-smi` samples, runs ten alternating
paired lifecycle repetitions, measures prefix reuse before and after cache
pressure, and ramps concurrency for 1K, 4K, 8K, and 16K-token prompt targets.

The app must already be deployed and the same live environment variables used
by `run-live` must be present:

```bash
scripts/modal-runtime.sh run-performance
```

The command verifies structured metric samples after a small discovery load
before continuing. The predeclared limit is one L4 for at most 3,600 GPU
seconds and less than one dollar of GPU list-price exposure. Cleanup stops the
app on success or failure. The evidence directory includes raw request results,
vLLM and GPU time series, paired lifecycle data, and
`performance-report.json`. Response text, endpoint credentials, and raw
authorization headers are not recorded.

Sessions-per-chip is reported as the maximum tested concurrency that remains
below a one-percent request error rate and a p95 TTFT no more than twice the
serial baseline for the same prompt target. This is an empirical L4 capacity
result for the pinned model, not a general production sizing claim.

## Targeted 8K reliability study

`reliability-config.json` predeclares a follow-up fixed-arrival-rate gate at an
8K-token prompt target. It measures 30 requests at each in-flight cap and
offered rate: 1 at 0.15 requests/second, 2 at 0.30 requests/second, and 4 at
0.60 requests/second. A point requires zero errors, p95 client schedule lag no
greater than two seconds, and p95 TTFT no greater than twice the serial point.

With the authenticated Modal app deployed, run:

```bash
scripts/modal-runtime.sh run-reliability
```

The command reuses the digest-pinned runtime and cached model, records 8K
request timing plus one-second GPU/vLLM samples, and stops the app on success or
failure. The maximum declared exposure is one L4 for 1,800 seconds and less
than $0.50 at the configured L4 rate. `reliability-report.json` contains the
gate decisions and aligned resource evidence. The fixed concurrency caps make
this an admission-controlled capacity result, not an unbounded open-loop load
test.

## Bounded KV offload comparison

`kv-offload-config.json` defines two sequential, isolated L4 arms. The
`hbm-only` arm replays an exact 8K session prefix after 160K tokens of unique
cache pressure. The `cpu-offload-prefetch` arm uses vLLM's native 20 GiB CPU
KV tier, issues the same exact prefix as an explicit prefetch, and then measures
the user replay. Run each arm only against its matching deployed endpoint:

```bash
scripts/modal-runtime.sh run-kv-offload-arm hbm-only
scripts/modal-runtime.sh run-kv-offload-arm cpu-offload-prefetch
python3 -m poc.kv_offload_report \
  --baseline-dir <hbm-evidence> --offload-dir <offload-evidence> \
  --output <comparison.json>
```

For live runs, invoke `poc.modal_proxy_run` with
`uvx --from 'modal==1.7.0' python`.
It creates a disposable proxy token, scopes it only to `main`, passes it to the
child process in memory, and deletes it in a `finally` block. Credentials are
not copied into this harness or written to evidence.

The gate requires metric evidence of both CPU-tier store and load traffic, no
offload allocation failures, and lower median replay TTFT. It separately
reports total prefetch-plus-replay time. Three repetitions are directional,
not a production SLO sample. The connector is content-addressed automatic
offload: the external lifecycle loop chooses when to request the stable prefix,
but vLLM does not expose session-directed demotion through this route.

Each arm is capped at 1,800 L4 seconds and $0.50 of declared GPU list-price
exposure. Cleanup stops the Modal app even on failure, so the arms cannot keep
separate GPU containers running accidentally.

## Mixed-session KV policy screening

`kv-screening-config.json` predeclares a single-container screening comparison
of no prefetch, synchronous prefetch, and prefetch started 0.5 seconds before
the scheduled user resumption. Each policy receives 15 randomized sessions in
each of the 5-second and 30-second minimum-idle phases: 30 samples per policy
and 90 measured resumptions total. Every phase seeds distinct exact 8K session
prefixes and applies 20 unique 8K pressure requests before replay.

The user resumption schedule remains fixed at 0.30 requests per second with an
in-flight cap of two. The report records actual idle time, client schedule lag,
replay TTFT, user-visible resume time, and prefetch-to-completion time. The
screening gate requires balanced samples, zero errors, p95 schedule lag no
greater than two seconds, observed connector store/load activity, zero
allocation failures, and at least one prefetch policy improving median
user-visible latency over on-demand loading.

With the offload endpoint deployed, the disposable-token wrapper runs the
study and stops the app:

```bash
PYTHONPATH=. uvx --from 'modal==1.7.0' python -m poc.modal_proxy_run \
  --arm cpu-offload-screening \
  --endpoint '<offload endpoint>/v1/completions' \
  --output-dir artifacts/modal-kv-screening-<run-id>
```

The immutable runtime image and cached model are reused. The contract caps one
L4 at 900 seconds and $0.20 of GPU exposure, with a $0.35 total Modal-cost cap.
Thirty resumptions per policy are a screening sample, not a production p95,
p99, or low-error-rate qualification.

The phase labels are lower-bound scheduling targets, not exact per-session idle
times. Seeding, pressure, and the fixed arrival series add session-specific
delay, so the report includes the actual idle distribution and does not assume
the two phases form non-overlapping cohorts.

## Isolated CPU-tier retention sweep

`kv-retention-config.json` predeclares the working-set boundary screen at 1,
4, 8, 12, and 16 distinct exact 8K session prefixes. Every point starts in a
fresh Modal app lifecycle, seeds only that point's working set, applies the
same 20-by-8K pressure wave, checks an unseeded negative control, and then
replays every seeded prefix. Independent lifecycles prevent retained blocks
from an earlier point from changing a later result.

Seed and pressure requests use a concurrency cap of two. The retention
variable is cumulative unique KV volume; higher burst concurrency is outside
this capacity gate and can introduce transport failures without adding useful
capacity information.

The generator places a unique identifier in the first KV block and fills the
remaining context with a one-token repeated body. The study aborts unless the
server-reported prompt-token count is within five percent of 8K; configured
string length is not accepted as evidence of token count.

The first stage runs every point once. If a first miss appears, only that point
and the preceding passing point receive a second independent lifecycle. This
adaptive stop rule caps the complete screen at seven lifecycles. A point passes
only when every seeded replay loads its complete cacheable prefix: the report
derives the expected full-block token count from the server-reported prompt
length and requires both that many external-hit tokens and the corresponding
KV load bytes. Positive but incomplete evidence is classified as partial
retention and fails the point. The gate also requires no load or hit activity
for the unseeded control, observed store bytes, zero request errors, and zero
allocation failures.

Deploy the offload endpoint before each point, then use the disposable-token
wrapper:

```bash
PYTHONPATH=. uvx --from 'modal==1.7.0' python -m poc.modal_proxy_run \
  --arm cpu-offload-retention \
  --session-count 4 \
  --endpoint '<offload endpoint>/v1/completions' \
  --output-dir artifacts/modal-kv-retention-4-<run-id>
```

The wrapper stops the app after every point. Redeploying reuses the immutable
runtime image and cached model volume while creating a clean HBM and CPU KV
state. The contract permits at most 600 L4 seconds per lifecycle, $0.95 of
aggregate L4 exposure, and $1.00 of aggregate Modal exposure. A one-lifecycle
point is boundary-screening evidence; repeatability is claimed only after the
predeclared confirmation run.

## Boundaries

- No GPU, KV-cache, TTFT, throughput, cost, or production claim is supported by
  the protocol gate.
- `CRASHED` is recoverable; only explicit session deletion is terminal.
- Correlation identifiers are not credentials.
- The external runtime serializes stateful tool calls within one session.
- A live Modal run requires a separate explicit decision after local evidence.

## Four-session 24 GiB tier validation

`kv-tier-validation-config.json` defines a separate validation contract for a
24 GiB CPU KV tier. It does not change the completed 20 GiB retention sweep or
the meaning of its artifacts. Each lifecycle seeds four approximately 8K
prefixes, applies twenty unique approximately 8K pressure requests at
concurrency two, issues one unique negative control, and replays all four
prefixes serially. Lifecycle one uses replay order `1, 2, 3, 4`; lifecycle two
uses `4, 3, 2, 1`.

Every lifecycle must reconcile 29 successful requests and use the pinned
Qwen3-1.7B revision, immutable runtime image, one L4, exactly 24 GiB of CPU KV,
and an exact 44 GiB Modal memory request and hard limit. The report derives cacheable blocks from
each request's server-reported prompt-token count. It requires exact
pre-replay store-byte conservation, exact per-replay external-hit and load-byte
deltas, connector store/load timing, an unseeded control miss, zero allocation
failures, error-free bracketed telemetry with no gap above 2.5 seconds, and
four complete replays. Successful completion in one container task under the
attested hard limit is the memory acceptance gate. Cgroup peak, sampled
process-tree RSS, and provider memory statistics are diagnostics when available.

Before the 29-request workload, the harness queries Modal's deployed Function
metadata and requires the configured URL to belong to
`serve_topology1_offload_24g`. One authenticated warm-up then triggers the only
GPU container. The harness requires an exact runtime attestation for the signed
image digest, model revision, vLLM 0.31.0, L4 identity, 44 GiB requested hard
limit, 24 GiB connector, one-second sampler, external-hit telemetry, and the
CPU-offload gauge. Lazy store/load series are validated after the operation
that creates them. Failure stops the app before seed or pressure traffic begins.

Logs are scoped to that Function and retain Function and container IDs. The
evidence bundle also includes Modal Function info, calls, stats, provider CPU,
memory and GPU metrics, the full streamed and tail logs, NVIDIA identity,
package versions, the vLLM command, request timings, cgroup memory, process-tree
RSS, and all request-aligned connector counter windows. The GPU-time bound is
the conservative client wall-clock interval from the request that can allocate
the GPU through successful `modal app stop`, not merely study execution time.
Provider statistics are best-effort and may be delayed; first-party logs and
cgroup/vLLM samples are the validity source, while provider exports are retained
for RCA and later billing reconciliation. Exports use the immutable Function ID
captured before allocation, so they remain addressable after App stop.

Modal provider memory averages, percentiles, cgroup peak, and process RSS do not
determine acceptance. The contract instead requires exact 44 GiB request/limit
attestation followed by complete error-free workload execution with no task
replacement, OOM termination, or allocation failure.

The Modal deployment exposes `serve_topology1_offload_24g`. Deploy a fresh app
lifecycle before each run, then use the disposable-token wrapper:

```bash
PYTHONPATH=. uvx --from 'modal==1.7.0' python -m poc.modal_proxy_run \
  --arm cpu-offload-tier-validation \
  --lifecycle-index 1 \
  --endpoint '<24 GiB offload endpoint>/v1/completions' \
  --output-dir artifacts/modal-kv-tier-validation-1-<run-id>
```

Run lifecycle index two only after redeploying the stopped app. An invalid
lifecycle is not replaced automatically. Every attempt counts against the
1,200 aggregate GPU-second, $0.27 aggregate L4, and $0.65 aggregate Modal
ceilings. Combine two valid lifecycle reports with:

```bash
PYTHONPATH=. python3 -m poc.kv_tier_validation_aggregate \
  --output artifacts/modal-kv-tier-validation-aggregate-<run-id>.json \
  artifacts/modal-kv-tier-validation-1-<run-id> \
  artifacts/modal-kv-tier-validation-2-<run-id>
```

A two-lifecycle pass supports only the bounded claim that the 24 GiB CPU KV
tier restored all four seeded prefixes at replay time under this exact pinned
configuration and fixed pressure workload. It is not production sizing or an
SLO sample.

The passing runs have a permanent security-reduced publication under
`evidence/kv-tier-schema2/`. It retains exact checks, counters, timing, costs,
public image/model provenance, and hashes of the raw local reports while
removing provider identities and operational correlation data. CI verifies the
bundle with `poc.publish_kv_tier_evidence`; raw artifacts remain ignored.
The completed schema-2 run's original pricing contract is archived beside the
published evidence as `evidence/kv-tier-schema2/experiment-config.json`; future
runs use the current contract and never rewrite historical cost assumptions.

## Integrated pre-GPU gate

### Zero-GPU cross-plane protocol model

`cross-plane-signal-contract.json` defines the versioned seven-signal contract
between the router and Agent Substrate. The executable model covers actor JWT
verification, caller-header replacement, tenant and actor-UID session
separation, advisory stream duplicate and gap handling, Substrate-owned
suspend/resume policy, and router-owned session KV demote, prefetch, and
release effects.

Generate its report without a cluster, network request, or GPU:

```bash
PYTHONPATH=. python3 -m poc.zero_gpu_protocol_gate \
  --output artifacts/zero-gpu-protocol-model.json
```

The report stage is `zero-gpu-cross-plane-protocol-model`. It uses a fake
policy and fake KV controller and therefore cannot satisfy the one-EPP kind
gate or authorize a GPU run. The deployed gate must exercise the same contract
through verified Gateway identity, one EPP, Agent Substrate lifecycle events,
and a session-addressable KV controller.

`pre-gpu-gate-config.json` is the fail-closed contract for the next integrated
Topology 2 run. It requires the real CPU-only runtime gate, clean pinned source
identities, authenticated router-to-Substrate gRPC, signals 1–4 from router
hooks, Substrate policy driving actor control, actor JWT verification, mTLS,
and gap fail-closed behavior. Generate the runtime evidence and final report:

```bash
PYTHONPATH=. python3 -m poc.zero_gpu_runtime_gate \
  --router-source <llm-d-router-checkout> \
  --substrate-source <agent-substrate-checkout> \
  --output <real-zero-gpu-runtime.json>

PYTHONPATH=. python3 -m poc.pre_gpu_gate \
  --capability-report <zero-gpu-capability.json> \
  --protocol-model-report <zero-gpu-protocol-model.json> \
  --runtime-report <real-zero-gpu-runtime.json> \
  --image-manifest topology2-images.json \
  --llmd-source <llm-d-checkout> \
  --router-source <llm-d-router-checkout> \
  --substrate-source <agent-substrate-checkout> \
  --output <integrated-pre-gpu-report.json>
```

The live wrapper additionally requires that report through
`--integrated-preflight-report`. This report authorizes only the next bounded
GPU validation; it does not claim that GPU inference has already run.

Future bounded runs pin eight physical CPU cores, an equal CPU hard limit,
44 GiB requested and limited memory, a two-second scale-down window, Modal
1.7.0, and the current declared L4 rate. The $0.325 lifecycle and $0.65
aggregate ceilings include requested GPU, CPU, and memory resources. Raw logs
and local diagnostics remain local; `poc.evidence_bundle` produces a redacted,
checksummed `publishable/` directory and `poc.rca_report` assigns one stable RCA
category before publication.

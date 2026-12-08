# Agent lifecycle PoC

For a one-page view of both measured plots and the headline interpretation,
see [REVIEW.md](REVIEW.md).

This experiment isolates completion-driven Agent Substrate lifecycle behavior
without a model server or GPU. It does not measure llm-d inference performance.

`RESULTS.md` records the first real one-actor completion-wake and always-on
runs, including the evidence that is still required before drawing comparative
resource conclusions.

The actor submits a deterministic delayed request to a durable mock broker. An
external controller asks Substrate to suspend the actor after submission. Once
the broker has committed the result, the controller sends a completion request
through `atenet-router`. Ingress resumes the actor, which retrieves the stored
result and completes the turn exactly once.

The controller is external because current Substrate deployments expose actor
suspension through the control plane. The actor itself has no control-plane
credentials. Completion ingress uses Substrate's supported automatic resume
path.

## Protocol

- `POST /v1/requests`: submit asynchronous work to the broker.
- `GET /v1/requests/{request_id}`: read pending or committed result state.
- `POST /v1/turns`: make the actor submit one broker request.
- `POST /v1/completions`: notify the actor after result commit.
- `(request_id, generation)`: stable completion and deduplication identity.

The broker stores requests and terminal results in SQLite. Result state is
therefore retained across broker process restarts. The actor stores turn state
in SQLite so a Substrate snapshot or durable volume preserves it.

## Local protocol tests

```bash
cd experiments/agentic-lifecycle-poc
python3 -m unittest discover -s tests -v
```

The local tests prove commit-before-notify enforcement, idempotent submission,
exactly-once application completion under duplicate notification, recovery of
committed broker and actor state across process restarts before notification,
and five concurrent actors using an OpenAI-compatible fake inference endpoint.
They do not prove Substrate suspend or resume behavior or durable notification
delivery: the experiment controller currently observes committed results and
drives completion callbacks.

The fake endpoint can also replace the timer backend in the real local
Substrate deployment without allocating a GPU:

```bash
POC_USE_FAKE_INFERENCE=1 \
SUBSTRATE_WORKER_IMAGE=<digest-pinned-worker-image> \
scripts/deploy-poc.sh

PYTHONPATH=. python3 -m poc.experiment \
  --actors 5 \
  --repetitions 3 \
  --delay-ms 0 \
  --ate-cli /path/to/substrate/bin/kubectl-ate \
  --inference-description "OpenAI-compatible local fake endpoint; no LLM and no GPU" \
  --duplicate-notifications \
  --output-dir artifacts/local-fake-five-actor
```

In this mode the broker forwards each request over HTTP, adds its durable
request ID as `X-Request-Id`, and commits the OpenAI-compatible response before
the actor is notified. The fake service defaults to a deterministic two-second
response delay so suspension and wake behavior remain visible.

## Real Substrate flow

The intended one-actor flow is:

1. Run the mock broker as a Kubernetes service.
2. Run the actor as an Agent Substrate actor with broker egress allowed.
3. Start `kubectl ate proxy actor` on local port 8000.
4. Port-forward the broker on local port 8081.
5. Run the controller:

```bash
PYTHONPATH=. python3 -m poc.controller \
  --actor-url http://localhost:8000 \
  --broker-url http://localhost:8081 \
  --atespace llm-d-agentic-poc \
  --actor-name agent-1 \
  --ate-cli /path/to/substrate/bin/kubectl-ate \
  --kube-context kind-llmd-agentic-poc \
  --delay-ms 5000 \
  --send-duplicate
```

The files under `manifests/` deploy a dedicated five-worker gVisor pool, broker,
actor template, and per-actor egress policy. `scripts/deploy-poc.sh` builds and
pushes the PoC image to the local kind registry and creates the resources. It
requires `SUBSTRATE_WORKER_IMAGE` to be the digest-pinned gVisor worker image
built by the matching Substrate checkout.

## Repeated five-actor comparison

`poc.experiment` runs paired completion-wake and always-on trials. It starts
five authenticated actor proxies, alternates arm order between repetitions,
and brackets every trial with synchronous suspension. The analysis parses
Substrate's authoritative `ate.actor.state_changed` records from every current
API-server replica. Total actor running time is the interval from a committed
`running` transition to the next committed non-running transition, summed
across the actors in a trial. Resume and
suspend transition time is reported separately as lifecycle overhead.
Each trial also stores terminal per-turn state and aggregate evidence counts for
unique requests, terminal and successful turns, notification attempts,
retrieved results, duplicate notifications, and duplicate application
completions. The manifest labels the completion delivery as controller-driven;
it does not claim a durable notifier.

```bash
PYTHONPATH=. python3 -m poc.experiment \
  --actors 5 \
  --repetitions 3 \
  --delay-ms 2000 \
  --ate-cli /path/to/substrate/bin/kubectl-ate \
  --output-dir artifacts/five-actor

PYTHONPATH=. python3 -m poc.plot_results \
  --comparison artifacts/five-actor/comparison.csv \
  --output-dir artifacts/five-actor
```

The mock delay isolates lifecycle-policy behavior without requiring an LLM or
GPU. These results must not be presented as inference throughput, GPU savings,
or production cost measurements.

## GitHub image and Modal routing smoke test

The `Agentic Topology 1 Modal Image` GitHub workflow builds a Linux/AMD64 image
containing pinned vLLM, llm-d EPP, and Envoy binaries. The build uses GitHub
Actions layer caching, publishes commit and branch tags to
`ghcr.io/tryambak2019/llm-d-agentic-topology1`, signs the immutable digest with
keyless cosign, and uploads the digest reference as a workflow artifact.

`scripts/run-topology1-modal.sh` follows the same bounded validation pattern as
the fixed-slot recovery harness: resolve the GitHub image to an immutable
digest, stage `Qwen/Qwen3-1.7B` on CPU-backed storage, allocate one Modal GPU
for validation, persist evidence, and return the GPU Function to zero
containers. The default GPU is an NVIDIA L4.

```bash
cd experiments/agentic-lifecycle-poc
scripts/run-topology1-modal.sh status
scripts/run-topology1-modal.sh deploy-endpoint
scripts/run-topology1-modal.sh all L4
```

The Modal definition accepts only an `image@sha256:<digest>` reference. Modal
imports that GitHub-built runtime; it does not install or assemble the vLLM,
EPP, or Envoy runtime locally.

The Modal validation sends five live requests through Envoy, the llm-d EPP,
and vLLM. It establishes that the no-Kubernetes inference route runs on the
selected GPU image. It does not connect the remote endpoint to the local Agent
Substrate actors, so it does not complete the end-to-end Topology 1 demo or
replace the lifecycle measurements above.

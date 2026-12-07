# Agent lifecycle PoC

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
and exactly-once application completion under duplicate notification. They do
not prove Substrate suspend or resume behavior.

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

The files under `manifests/` deploy a dedicated two-worker gVisor pool, broker,
actor template, and per-actor egress policy. `scripts/deploy-poc.sh` builds and
pushes the PoC image to the local kind registry and creates the resources. It
requires `SUBSTRATE_WORKER_IMAGE` to be the digest-pinned gVisor worker image
built by the matching Substrate checkout.

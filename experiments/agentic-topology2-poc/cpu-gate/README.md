# Topology 2 CPU qualification gate

This overlay exercises the real Router-to-Substrate transport on the local
ARM64 kind cluster without requesting or allocating a GPU. It uses the real
Substrate actor issuer, a projected rotating EPP pod certificate, the
service-DNS trust bundle, one digest-pinned EPP, and a digest-pinned inference
simulator.

The gate deliberately does not claim GPU KV offload. No KV controller is
installed in this cluster, so the optional KV-controller mTLS client remains
disabled here; its fail-closed transport is covered by the zero-GPU integration
tests. GPU KV movement remains the later, separately authorized gate.

`deployment-lock.json` is the authoritative input record. The public JWKS is
refreshed from `https://idp.ate-system.svc/openid/v1/jwks` immediately before
deployment and mounted read-only. The EPP rereads it for each request. No
private key or bearer token is committed.

Pass conditions are: the node advertises no GPU, all four images resolve by
digest for ARM64, ate-api and the EPP roll out, the EPP certificate authenticates
as `spiffe://cluster.local/ns/topology2-cpu-gate/sa/topology2-cpu-gate-epp`, an actor JWT
is accepted while spoofed identity headers are ignored, a streamed tool call
produces signals 1 through 4 at ate-api, and the selected actor ends suspended.
The gate also requires the native `atenet-router` SPIFFE principal to retain its
ingress-router role and its deployment to be ready; the GPU workload uses that
authenticated CONNECT path to reach the actor.

Run the complete gate with:

```sh
ROUTER_ROOT=/path/to/llm-d-router \
SUBSTRATE_ROOT=/path/to/substrate \
./run-gate.sh
```

The runner temporarily scales only the CPU inference simulator to zero, submits
a valid request, and restores it. This gives `session_waits` a real router
residence time above the Substrate policy's 250 ms threshold; no signal is
fabricated. The cleanup trap restores the simulator if the run is interrupted.

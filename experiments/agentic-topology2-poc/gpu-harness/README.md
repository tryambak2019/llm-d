# Topology-2 GPU harness

This harness is separate from the historical Topology-1 Modal harness. It does
not import, invoke, or modify `experiments/agentic-lifecycle-poc` or the
Topology-1 scripts in this directory.

The qualified Router EPP and Substrate control plane remain in the local kind
cluster. A short-lived bridge pod is selected as the EPP model endpoint and
streams inference to an authenticated, inference-only Modal vLLM endpoint.
Consequently the actor JWT, all four observed router signals, EPP-to-Substrate
mTLS identity, policy decisions, and actor suspend/resume remain on the real
Topology-2 path.

## Safety contract

- `topology2-gpu-config.json` must explicitly authorize the run and pin the
  runtime and bridge images by digest.
- The integrated zero-GPU report and deployed CPU qualification must pass.
- Every source checkout must be clean and contain its qualified revision.
- Deployment validation must observe zero GPU containers before the request.
- A 240-second watchdog stops the unique per-run Modal app. This stays below
  the qualification actor token's five-minute lifetime.
- Cleanup, RCA, and allowlisted/redacted evidence publication execute from the
  EXIT finalizer on every termination path.
- CI builds and caches images but never invokes the GPU runner.

After the workflow has produced immutable image references and those references
have been committed to the config, one human-authorized run is:

```bash
TOPOLOGY2_GPU_RUN_AUTHORIZED=one-topology2-gpu-lifecycle \
TOPOLOGY2_PROVIDER_BUDGET_CONFIRMED=yes \
uvx --from modal==1.7.0 python -m poc.topology2_gpu_proxy_run \
  --output-dir artifacts/topology2-gpu-$(date -u +%Y%m%d-%H%M%S) \
  --integrated-report /absolute/path/integrated-pre-gpu-report.json \
  --llmd-source /absolute/path/llm-d \
  --router-source /absolute/path/llm-d-router \
  --substrate-source /absolute/path/substrate
```

Do not run that command merely to test the harness. Unit tests, shell syntax
checks, image builds, and authorization with `gpu_run_authorized=false` are all
zero-GPU operations.

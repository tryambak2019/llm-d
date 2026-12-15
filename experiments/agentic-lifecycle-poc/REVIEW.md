# Topology 1: five-actor lifecycle with real llm-d inference

- **Methods:** Always-on and Wake-on-completion
- **Repetitions per method:** 1 paired run
- **Actors per test:** 5
- **Inference route:** Envoy → llm-d EPP → vLLM
- **Model:** Qwen/Qwen3-1.7B at a pinned revision
- **Accelerator:** 1 NVIDIA L4 on Modal
- **Measurement condition:** Endpoint warmed before the test

## Worker use versus time to finish

![Comparison of the Always-on and Wake-on-completion critical paths, actor-active timelines, actor-worker time consumed, and time until all five actors finished.](artifacts/modal-topology1-actors/topology1-resource-latency-tradeoff.svg)

## Demonstrated

- Topology 1 completed with live llm-d inference.
- Agent Substrate → Envoy → EPP → vLLM integration validated.
- Actors suspended during inference and resumed when results were ready.

## Out of scope

- GPU savings, utilization, energy, or cost reduction
- HBM usage, KV-cache placement, demotion, or prefetch effects
- Throughput, TTFT, or statistically stable latency estimates
- Cold-start behavior, production resilience, or production readiness

For detailed measurements and methodology, see [RESULTS.md](RESULTS.md).

# Published native live bounded evidence

This directory contains the security-reduced publication of one bounded live
native Responses lifecycle. The pinned Qwen3-1.7B endpoint selected strict
state tools, five real Agent Substrate actors committed one durable effect each,
and all five native continuations completed. The declared reply-loss replay and
external-loop restart recovery both passed.

Verify from the experiment directory:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 \
  -m poc.publish_native_live_evidence verify \
  --evidence-dir evidence/native-live-bounded
```

`MANIFEST.json` binds the sanitized report. `RAW-SHA256SUMS` binds every file
in the locally retained ignored evidence directory without publishing its
contents or operational values.

The result proves one bounded mechanism lifecycle. It is not production
reliability, capacity, throughput, latency-percentile, or production-identity
evidence.

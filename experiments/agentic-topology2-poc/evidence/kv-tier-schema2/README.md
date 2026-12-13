# Published schema-2 KV-tier evidence

This directory is the permanent, security-reduced counterpart of the locally
retained raw Modal evidence. It follows the Topology 1 precedent of committing
small machine-readable reports beside the experiment while keeping credentials
and bulky runtime output out of Git.

The bundle contains two independently valid lifecycle reports and their
aggregate. Both lifecycles used the pinned Qwen3-1.7B revision, immutable image,
one L4, exactly 24 GiB of CPU KV, and an exact 44 GiB Modal hard memory limit.
Replay order was rotated between lifecycles.

Verify from the experiment directory:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 \
  -m poc.publish_kv_tier_evidence verify \
  --evidence-dir evidence/kv-tier-schema2
```

`MANIFEST.json` binds each published file and records the SHA-256 hashes of the
raw local source reports. `RAW-SHA256SUMS` is the plain-text equivalent for
offline comparison. The raw reports and logs are intentionally not committed.

The result supports only the bounded retention statement recorded in
`../../RUN-RESULTS-20261212.md`. It is not production sizing, p95/p99 evidence,
an observed-peak claim, or proof of session-directed KV placement.

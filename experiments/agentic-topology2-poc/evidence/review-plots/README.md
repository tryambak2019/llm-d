# Topology 2 review plots

These dependency-free SVGs turn the committed sanitized evidence into
maintainer-facing roadmap, contract, and feasibility comparisons. They contain
no endpoint, provider object, actor, tool-call, response, or credential values.

- `protocol-contract-coverage.svg`: authenticated identity, transport, and the
  seven proposed cross-plane signals
- `live-mechanism-accounting.svg`: bounded live actor time and causal/recovery
  counts
- `kv-retention-feasibility.svg`: replay TTFT across two independent forward
  and reverse retention lifecycles
- `bounded-budget-utilization.svg`: measured time and estimated cost relative
  to the predeclared experiment caps

Regenerate from the experiment directory:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 \
  -m poc.plot_topology2_review \
  --contract evidence/review-contract.json \
  --native-report evidence/native-live-bounded/run-report.json \
  --kv-lifecycle-1 evidence/kv-tier-schema2/lifecycle-1-report.json \
  --kv-lifecycle-2 evidence/kv-tier-schema2/lifecycle-2-report.json \
  --kv-aggregate evidence/kv-tier-schema2/aggregate-report.json \
  --kv-config evidence/kv-tier-schema2/experiment-config.json \
  --output-dir evidence/review-plots
```

`MANIFEST.json` binds every input and generated SVG. Tests fail if the committed
plots do not exactly match the generator.

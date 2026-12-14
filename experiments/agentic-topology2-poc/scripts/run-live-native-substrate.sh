#!/usr/bin/env bash

set -euo pipefail

readonly root="$(cd "$(dirname "$0")/.." && pwd)"
readonly config="$root/modal-config.json"
readonly output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/live-native-substrate-$(date -u +%Y%m%d-%H%M%S)}"
readonly preflight_report="${TOPOLOGY2_PREFLIGHT_REPORT:-}"
readonly actors="${TOPOLOGY2_ACTOR_COUNT:-$(jq -r .actor_count "$config")}"
readonly actor_prefix="${TOPOLOGY2_ACTOR_PREFIX:-topology2-agent}"
readonly namespace="${TOPOLOGY2_NAMESPACE:-llm-d-agentic-topology2}"
readonly context="${KUBECTL_CONTEXT:-kind-llmd-agentic-poc}"
readonly ate_cli="${ATE_CLI:-kubectl-ate}"
readonly substrate_source="${SUBSTRATE_SOURCE_ROOT:-$root/../../../substrate}"

if [[ -z "$preflight_report" ]]; then
  printf 'Error: TOPOLOGY2_PREFLIGHT_REPORT must name a passing local report\n' >&2
  exit 2
fi

cd "$root"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m poc.live_native_substrate_gate \
  --preflight-report "$preflight_report" \
  --actors "$actors" \
  --actor-prefix "$actor_prefix" \
  --atespace "$namespace" \
  --ate-cli "$ate_cli" \
  --substrate-source "$substrate_source" \
  --kube-context "$context" \
  --output-dir "$output_dir"

#!/usr/bin/env bash

set -euo pipefail

readonly root="$(cd "$(dirname "$0")/.." && pwd)"
readonly config="$root/modal-config.json"
readonly output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/substrate-gate}"
readonly actors="${TOPOLOGY2_ACTOR_COUNT:-$(jq -r .actor_count "$config")}"
readonly actor_prefix="${TOPOLOGY2_ACTOR_PREFIX:-topology2-agent}"
readonly namespace="${TOPOLOGY2_NAMESPACE:-llm-d-agentic-topology2}"
readonly context="${KUBECTL_CONTEXT:-kind-llmd-agentic-poc}"
readonly ate_cli="${ATE_CLI:-kubectl-ate}"

args=(
  --actors "$actors"
  --actor-prefix "$actor_prefix"
  --atespace "$namespace"
  --ate-cli "$ate_cli"
  --kube-context "$context"
  --output-dir "$output_dir"
  --repetitions "${TOPOLOGY2_REPETITIONS:-$(jq -r .repetitions "$config")}"
  --inference-delay-ms "${TOPOLOGY2_INFERENCE_DELAY_MS:-2000}"
)
if [[ -n ${TOPOLOGY2_INFERENCE_URL:-} ]]; then
  args+=(--inference-url "$TOPOLOGY2_INFERENCE_URL")
  args+=(--inference-model "${TOPOLOGY2_INFERENCE_MODEL:-$(jq -r .model "$config")}")
  args+=(--inference-max-tokens "${TOPOLOGY2_MAX_TOKENS:-$(jq -r .max_tokens "$config")}")
  args+=(--inference-temperature "$(jq -r .temperature "$config")")
  args+=(--inference-timeout "${TOPOLOGY2_INFERENCE_TIMEOUT:-$(jq -r .inference_timeout_seconds "$config")}")
fi

cd "$root"
TOPOLOGY2_EVENT_LOG="$output_dir/events.jsonl" \
  PYTHONPATH=. python3 -m poc.substrate_experiment "${args[@]}"

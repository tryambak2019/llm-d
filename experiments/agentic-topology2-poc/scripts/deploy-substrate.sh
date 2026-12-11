#!/usr/bin/env bash

set -euo pipefail

readonly root="$(cd "$(dirname "$0")/.." && pwd)"
readonly context="${KUBECTL_CONTEXT:-kind-llmd-agentic-poc}"
readonly ate_cli="${ATE_CLI:-kubectl-ate}"
readonly namespace="${TOPOLOGY2_NAMESPACE:-llm-d-agentic-topology2}"
readonly actor_prefix="${TOPOLOGY2_ACTOR_PREFIX:-topology2-agent}"
readonly actor_count="${TOPOLOGY2_ACTOR_COUNT:-5}"
readonly worker_replicas="${TOPOLOGY2_WORKER_REPLICAS:-5}"
readonly worker_label="${TOPOLOGY2_WORKER_LABEL:-agentic-lifecycle-poc}"
readonly create_worker_pool="${TOPOLOGY2_CREATE_WORKER_POOL:-0}"
readonly actor_image="${TOPOLOGY2_ACTOR_IMAGE:-}"

fail() {
  printf 'Error: %s\n' "$1" >&2
  exit 1
}

for command in envsubst jq kubectl "$ate_cli"; do
  command -v "$command" >/dev/null || fail "$command is required"
done
[[ "$actor_image" == *@sha256:* ]] || \
  fail 'TOPOLOGY2_ACTOR_IMAGE must be an immutable image@sha256:<digest>'
[[ "$actor_count" =~ ^[1-9][0-9]*$ ]] || fail 'TOPOLOGY2_ACTOR_COUNT must be positive'

readonly digest="${actor_image##*@sha256:}"
readonly template="${TOPOLOGY2_TEMPLATE:-topology2-${digest:0:16}}"
export TOPOLOGY2_NAMESPACE="$namespace"
export TOPOLOGY2_ACTOR_IMAGE="$actor_image"
export TOPOLOGY2_TEMPLATE="$template"
export TOPOLOGY2_WORKER_REPLICAS="$worker_replicas"
export TOPOLOGY2_WORKER_LABEL="$worker_label"

if ! kubectl --context "$context" get namespace "$namespace" >/dev/null 2>&1; then
  kubectl --context "$context" create namespace "$namespace"
fi

if [[ "$create_worker_pool" == 1 ]]; then
  [[ -n ${SUBSTRATE_WORKER_IMAGE:-} ]] || \
    fail 'SUBSTRATE_WORKER_IMAGE is required when creating a WorkerPool'
  export SUBSTRATE_WORKER_IMAGE
  envsubst < "$root/manifests/workerpool.yaml.tmpl" |
    kubectl --context "$context" apply -f -
elif [[ "$create_worker_pool" == 0 ]]; then
  matching_pools=$(kubectl --context "$context" get workerpools.ate.dev -A \
    -l "workload=$worker_label" -o json | jq '.items | length')
  [[ "$matching_pools" -gt 0 ]] || \
    fail "no reusable WorkerPool has workload=$worker_label; set TOPOLOGY2_CREATE_WORKER_POOL=1 to create one"
else
  fail 'TOPOLOGY2_CREATE_WORKER_POOL must be 0 or 1'
fi

if ! "$ate_cli" --context "$context" get atespace "$namespace" >/dev/null 2>&1; then
  "$ate_cli" --context "$context" create atespace "$namespace"
fi

if ! "$ate_cli" --context "$context" get actor-template "$template" \
  -a "$namespace" >/dev/null 2>&1; then
  envsubst < "$root/manifests/actor-template.yaml.tmpl" |
    "$ate_cli" --context "$context" create actor-template -f -
fi

for actor_number in $(seq 1 "$actor_count"); do
  actor_name="${actor_prefix}-${actor_number}"
  if actor_json=$("$ate_cli" --context "$context" get actor "$actor_name" \
      -a "$namespace" -o json 2>/dev/null); then
    existing_template=$(jq -r '.actorTemplate.name // .actor_template.name // empty' \
      <<<"$actor_json")
    [[ "$existing_template" == "$template" ]] || \
      fail "actor $actor_name uses template $existing_template, expected $template; choose a new TOPOLOGY2_ACTOR_PREFIX or explicitly replace it"
  else
    "$ate_cli" --context "$context" create actor "$actor_name" \
      -a "$namespace" --template "$template"
  fi
done

printf 'Topology 2 resources are reusable and ready.\n'
printf 'namespace=%s template=%s actors=%s-1..%s\n' \
  "$namespace" "$template" "$actor_prefix" "$actor_count"

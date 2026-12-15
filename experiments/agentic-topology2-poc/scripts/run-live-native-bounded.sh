#!/usr/bin/env bash

set -euo pipefail

readonly root="$(cd "$(dirname "$0")/.." && pwd)"
readonly config="$root/modal-config.json"
readonly kv_config="$root/kv-tier-validation-config.json"
readonly base_app_name="$(jq -r .app "$config")"
readonly modal_client_version="$(jq -r .modal_client_version "$kv_config")"
readonly preflight_report="${TOPOLOGY2_PREFLIGHT_REPORT:-}"
readonly integrated_preflight_report="${TOPOLOGY2_INTEGRATED_PREFLIGHT_REPORT:-}"
readonly authorization="${TOPOLOGY2_GPU_RUN_AUTHORIZED:-}"
readonly run_id="$(date -u +%Y%m%d-%H%M%S)"
readonly app_name="$base_app_name-native-$run_id-$$"
readonly function_ref="$app_name/serve_topology1_offload_24g_native"
readonly output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/live-native-bounded-$run_id}"
readonly maximum_gpu_seconds="$(jq -r .cost.maximum_gpu_seconds_per_lifecycle "$kv_config")"
readonly actor_count="${TOPOLOGY2_ACTOR_COUNT:-$(jq -r .actor_count "$config")}"
readonly actor_prefix="${TOPOLOGY2_ACTOR_PREFIX:-topology2-agent}"
readonly atespace="${TOPOLOGY2_NAMESPACE:-llm-d-agentic-topology2}"
readonly kube_context="${KUBECTL_CONTEXT:-kind-llmd-agentic-poc}"
readonly ate_cli="${ATE_CLI:-$root/.local/bin/kubectl-ate}"
readonly substrate_source="${SUBSTRATE_SOURCE_ROOT:-$root/../../../substrate}"
modal=(uvx --from "modal==$modal_client_version" modal)
deployment_started=0

run_substrate_readiness() {
  local output="$1"
  (cd "$root" && PYTHONPATH=. python3 -m poc.native_substrate_preflight \
    --ate-cli "$ate_cli" \
    --substrate-source "$substrate_source" \
    --kube-context "$kube_context" \
    --atespace "$atespace" \
    --actor-prefix "$actor_prefix" \
    --actor-count "$actor_count" \
    --output "$output")
}

pre_gpu_cleanup() {
  if [[ "$deployment_started" == 1 ]]; then
    "${modal[@]}" app stop "$app_name" --yes >/dev/null 2>&1 || true
  fi
}
trap pre_gpu_cleanup EXIT

[[ "$authorization" == one-live-native-lifecycle ]] || {
  printf 'Error: explicit per-run GPU authorization is required\n' >&2
  exit 2
}
[[ -f "$preflight_report" ]] || {
  printf 'Error: TOPOLOGY2_PREFLIGHT_REPORT must name a passing local report\n' >&2
  exit 2
}
[[ "$(jq -r .status "$preflight_report")" == passed ]] || {
  printf 'Error: the zero-GPU capability preflight did not pass\n' >&2
  exit 2
}
[[ -f "$integrated_preflight_report" ]] || {
  printf 'Error: TOPOLOGY2_INTEGRATED_PREFLIGHT_REPORT is required\n' >&2
  exit 2
}
jq -e '.stage == "integrated-topology2-pre-gpu-gate" and
  .status == "passed" and .gpu_allocated == false' \
  "$integrated_preflight_report" >/dev/null || {
  printf 'Error: the integrated Topology 2 pre-GPU gate did not pass\n' >&2
  exit 2
}
[[ -n ${TOPOLOGY2_INFERENCE_MODEL:-} ]] || {
  printf 'Error: TOPOLOGY2_INFERENCE_MODEL is required\n' >&2
  exit 2
}
[[ -n ${MODAL_KEY:-} && -n ${MODAL_SECRET:-} ]] || {
  printf 'Error: MODAL_KEY and MODAL_SECRET are required\n' >&2
  exit 2
}

mkdir -p "$output_dir"
run_substrate_readiness "$output_dir/substrate-readiness-before.json"
fixture_dir="$output_dir/native-substrate-fixture"
mkdir -p "$fixture_dir"
ATE_CLI="$ate_cli" SUBSTRATE_SOURCE_ROOT="$substrate_source" \
  TOPOLOGY2_RESULTS_DIR="$fixture_dir" \
  "$root/scripts/run-native-substrate.sh" \
  > "$fixture_dir/run.log" 2>&1
jq -e \
  --arg revision "$(jq -r .expected.substrate_revision \
    "$output_dir/substrate-readiness-before.json")" \
  --argjson actor_count "$actor_count" \
  '.status == "passed" and .actor_count == $actor_count and
   .source.agent_substrate_commit == $revision' \
  "$fixture_dir/substrate-causal-gate.json" >/dev/null
run_substrate_readiness "$output_dir/substrate-readiness.json"
"${modal[@]}" app list --json > "$output_dir/modal-app-state-before.json"
"${modal[@]}" container list --json > "$output_dir/modal-containers-before.json"
"${modal[@]}" environment billing report main --for today \
  --resolution h --show-resources --json \
  > "$output_dir/modal-billing-before.json" \
  2> "$output_dir/modal-billing-before.err" || true
if jq -e --arg app_name "$app_name" \
  'any(.[]?; .description == $app_name)' \
  "$output_dir/modal-app-state-before.json" >/dev/null; then
  printf 'Error: unique per-run Modal App name already exists\n' >&2
  exit 2
fi
deployment_started=1
TOPOLOGY2_MODAL_APP_NAME="$app_name" TOPOLOGY2_RESULTS_DIR="$output_dir" \
  "$root/scripts/modal-runtime.sh" deploy \
  > "$output_dir/modal-deploy.log" 2>&1
"${modal[@]}" function info "$function_ref" --json \
  > "$output_dir/modal-function-info.json"
app_id="$(jq -er '.app_id | select(startswith("ap-"))' \
  "$output_dir/modal-function-info.json")"
TOPOLOGY2_RESPONSES_BASE_URL="$(jq -er \
  '.web_info.web_url | select(startswith("https://"))' \
  "$output_dir/modal-function-info.json")"
export TOPOLOGY2_RESPONSES_BASE_URL
"${modal[@]}" app list --json > "$output_dir/modal-app-state-deployed.json"
"${modal[@]}" container list --app-id "$app_id" --json \
  > "$output_dir/modal-containers-deployed.json"

(cd "$root" && PYTHONPATH=. python3 -m poc.native_lifecycle_control \
  --output "$output_dir/deployment-preflight.json" deployment \
  --before "$output_dir/modal-app-state-before.json" \
  --after "$output_dir/modal-app-state-deployed.json" \
  --containers "$output_dir/modal-containers-deployed.json" \
  --function-info "$output_dir/modal-function-info.json" \
  --endpoint "$TOPOLOGY2_RESPONSES_BASE_URL" \
  --preflight-report "$preflight_report" \
  --app-name "$app_name")

"${modal[@]}" function logs "$function_ref" -f --timestamps \
  --show-function-id --show-container-id > "$output_dir/modal.log" 2>&1 &
logger_pid=$!
watchdog_pid=0
gpu_started_epoch=0
gpu_started_iso=""
cleanup_done=0

cleanup() {
  if [[ "$cleanup_done" == 1 ]]; then
    return
  fi
  cleanup_done=1
  if [[ "$watchdog_pid" != 0 ]]; then
    kill "$watchdog_pid" >/dev/null 2>&1 || true
    wait "$watchdog_pid" >/dev/null 2>&1 || true
  fi
  kill "$logger_pid" >/dev/null 2>&1 || true
  wait "$logger_pid" >/dev/null 2>&1 || true
  "${modal[@]}" function logs "$function_ref" --tail 1000 --timestamps \
    --show-function-id --show-container-id \
    > "$output_dir/modal-tail.log" 2>&1 || true
  (cd "$root" && PYTHONPATH=. python3 -m poc.native_lifecycle_control \
    --output "$output_dir/runtime-identity.json" runtime \
    --logs "$output_dir/modal.log" "$output_dir/modal-tail.log") \
    >/dev/null 2>&1 || true

  stop_status=0
  if [[ -f "$output_dir/gpu-watchdog-stop-succeeded" ]]; then
    cp "$output_dir/gpu-watchdog-stop.log" "$output_dir/modal-stop.log"
    gpu_stopped_epoch="$(<"$output_dir/gpu-watchdog-stopped-epoch")"
    gpu_stopped_iso="$(<"$output_dir/gpu-watchdog-stopped-iso")"
  else
    "${modal[@]}" app stop "$app_id" --yes \
      > "$output_dir/modal-stop.log" 2>&1 || stop_status=$?
    gpu_stopped_epoch="$(date -u +%s)"
    gpu_stopped_iso="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  fi

  cleanup_passed=0
  for _ in {1..30}; do
    "${modal[@]}" app list --json \
      > "$output_dir/modal-app-state-after.json" 2>/dev/null || true
    "${modal[@]}" container list --app-id "$app_id" --json \
      > "$output_dir/modal-containers-after.json" 2>/dev/null || true
    if (cd "$root" && PYTHONPATH=. python3 -m poc.native_lifecycle_control \
      --output "$output_dir/cleanup-report.json" cleanup \
      --apps "$output_dir/modal-app-state-after.json" \
      --containers "$output_dir/modal-containers-after.json" \
      --app-id "$app_id") >/dev/null 2>&1; then
      cleanup_passed=1
      break
    fi
    sleep 2
  done

  if [[ "$gpu_started_epoch" != 0 ]]; then
    watchdog_triggered=false
    [[ ! -f "$output_dir/gpu-watchdog-triggered" ]] || watchdog_triggered=true
    jq -n \
      --arg started_at "$gpu_started_iso" \
      --arg stopped_at "$gpu_stopped_iso" \
      --argjson started_epoch "$gpu_started_epoch" \
      --argjson stopped_epoch "$gpu_stopped_epoch" \
      --argjson stop_status "$stop_status" \
      --argjson watchdog_triggered "$watchdog_triggered" \
      '{schema_version: 1, basis: "client wall-clock from the canary request through verified app stop, rounded up one second", started_at: $started_at, stopped_at: $stopped_at, upper_bound_seconds: (1 + $stopped_epoch - $started_epoch), app_stop_status: $stop_status, watchdog_triggered: $watchdog_triggered}' \
      > "$output_dir/gpu-window.json"
    "${modal[@]}" function calls "$function_ref" \
      --since "$gpu_started_iso" --until "$gpu_stopped_iso" --json \
      > "$output_dir/modal-function-calls.json" \
      2> "$output_dir/modal-function-calls.err" || true
    "${modal[@]}" function stats "$function_ref" \
      --since "$gpu_started_iso" --until "$gpu_stopped_iso" --json \
      > "$output_dir/modal-function-stats.json" \
      2> "$output_dir/modal-function-stats.err" || true
    "${modal[@]}" function metrics "$function_ref" \
      --group containers --group cpu --group memory --group gpu \
      --since "$gpu_started_iso" --until "$gpu_stopped_iso" \
      --bucket-size 1m --json \
      > "$output_dir/modal-function-metrics.json" \
      2> "$output_dir/modal-function-metrics.err" || true
  fi
  "${modal[@]}" environment billing report main --for today \
    --resolution h --show-resources --json \
    > "$output_dir/modal-billing-after.json" \
    2> "$output_dir/modal-billing-after.err" || true
  run_substrate_readiness \
    "$output_dir/post-run-substrate-readiness.json" >/dev/null 2>&1 || true
  (cd "$root" && PYTHONPATH=. python3 -m poc.native_lifecycle_control \
    --output "$output_dir/lifecycle-report.json" report \
    --output-dir "$output_dir") >/dev/null 2>&1 || true
  [[ "$cleanup_passed" == 1 ]] || \
    printf 'Error: cleanup did not reach zero tasks and containers\n' >&2
}
deployment_started=0
trap cleanup EXIT

gpu_started_epoch="$(date -u +%s)"
gpu_started_iso="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
(
  sleep "$maximum_gpu_seconds"
  touch "$output_dir/gpu-watchdog-triggered"
  if "${modal[@]}" app stop "$app_id" --yes \
    > "$output_dir/gpu-watchdog-stop.log" 2>&1; then
    date -u +%s > "$output_dir/gpu-watchdog-stopped-epoch"
    date -u +%Y-%m-%dT%H:%M:%SZ > "$output_dir/gpu-watchdog-stopped-iso"
    touch "$output_dir/gpu-watchdog-stop-succeeded"
  else
    touch "$output_dir/gpu-watchdog-stop-failed"
  fi
) &
watchdog_pid=$!

(cd "$root" && PYTHONPATH=. python3 -m poc.native_model_canary \
  --preflight-report "$preflight_report" \
  --local-http-diagnostic \
  "$output_dir/native-model-canary-http-error.local.json" \
  --output "$output_dir/native-model-canary.json")
ATE_CLI="$ate_cli" SUBSTRATE_SOURCE_ROOT="$substrate_source" \
  TOPOLOGY2_RESULTS_DIR="$output_dir" \
  "$root/scripts/run-live-native-substrate.sh"

cleanup
trap - EXIT
jq -e '.status == "passed"' "$output_dir/lifecycle-report.json" >/dev/null
(cd "$root" && PYTHONPATH=. python3 -m poc.rca_report \
  --root "$output_dir" --output "$output_dir/rca-report.json")
(cd "$root" && PYTHONPATH=. python3 -m poc.evidence_bundle \
  --source "$output_dir" --destination "$output_dir/publishable")
printf 'Bounded live native evidence saved to %s\n' "$output_dir"

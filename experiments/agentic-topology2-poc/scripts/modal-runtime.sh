#!/usr/bin/env bash
# Explicit-only Modal controls. No command here is called by GitHub Actions.

set -euo pipefail

readonly root="$(cd "$(dirname "$0")/.." && pwd)"
readonly repository_root="$(git -C "$root" rev-parse --show-toplevel)"
readonly modal_app="$repository_root/experiments/agentic-lifecycle-poc/modal_topology1.py"
readonly config="$root/modal-config.json"
readonly performance_config="$root/performance-config.json"
readonly reliability_config="$root/reliability-config.json"
readonly kv_offload_config="$root/kv-offload-config.json"
readonly kv_screening_config="$root/kv-screening-config.json"
readonly kv_retention_config="$root/kv-retention-config.json"
readonly kv_tier_validation_config="$root/kv-tier-validation-config.json"
readonly proven_image="$(jq -r .runtime_image "$config")"
readonly runtime_image="${TOPOLOGY2_MODAL_IMAGE:-$proven_image}"
readonly cpu_runtime_image="${TOPOLOGY2_MODAL_CPU_IMAGE:-}"
readonly modal_app_name="$(jq -r .app "$config")"
readonly modal_client_version="1.7.0"
modal=(uvx --from "modal==$modal_client_version" modal)

[[ "$runtime_image" == *@sha256:* ]] || {
  printf 'Error: TOPOLOGY2_MODAL_IMAGE must be image@sha256:<digest>\n' >&2
  exit 2
}

case "${1:-}" in
  config)
    output="${2:-$root/artifacts/modal-live/config.json}"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" PYTHONPATH=. \
      python3 -m poc.modal_preflight --output "$output")
    ;;
  preflight)
    output="${2:-$root/artifacts/modal-live/config.json}"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" PYTHONPATH=. \
      python3 -m poc.modal_preflight --require-live --output "$output")
    ;;
  status)
    "${modal[@]}" app list --json
    ;;
  stage)
    # CPU-only model download; Modal Volume marker makes repeats no-ops.
    (cd "$repository_root" && LLMD_TOPOLOGY1_IMAGE="$runtime_image" \
      "${modal[@]}" run "$modal_app::stage")
    ;;
  probe-runtime)
    run_id="$(date -u +%Y%m%d-%H%M%S)"
    output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/modal-runtime-probe-$run_id}"
    mkdir -p "$output_dir"
    # This imports the exact pinned closure image into a 0.125-CPU/512-MiB
    # Function. It does not attach a GPU, model Volume, or application Secret.
    (cd "$repository_root" && LLMD_TOPOLOGY1_IMAGE="$runtime_image" \
      "${modal[@]}" run "$modal_app::probe") \
      > "$output_dir/modal-runtime-probe.log" 2>&1
    python3 - "$output_dir/modal-runtime-probe.log" \
      "$output_dir/modal-runtime-capabilities.json" <<'PY'
import json
import sys
from pathlib import Path

source = Path(sys.argv[1])
destination = Path(sys.argv[2])
records = []
for line in source.read_text(encoding="utf-8").splitlines():
    try:
        candidate = json.loads(line)
    except json.JSONDecodeError:
        continue
    if (
        isinstance(candidate, dict)
        and candidate.get("event") == "topology2_modal_runtime_capability_probe"
    ):
        records.append(candidate)
if len(records) != 1:
    raise SystemExit(f"expected one structured capability record, found {len(records)}")
destination.write_text(json.dumps(records[0], indent=2, sort_keys=True) + "\n")
PY
    printf 'Modal CPU runtime evidence saved to %s\n' "$output_dir"
    ;;
  deploy)
    # First request can allocate a GPU; the endpoint scales back to zero.
    (cd "$repository_root" && LLMD_TOPOLOGY1_IMAGE="$runtime_image" \
      "${modal[@]}" deploy "$modal_app")
    ;;
  deploy-cpu)
    [[ "$cpu_runtime_image" == *@sha256:* ]] || {
      printf 'Error: TOPOLOGY2_MODAL_CPU_IMAGE must be image@sha256:<digest>\n' >&2
      exit 2
    }
    # Deployment imports the CPU image but does not start an inference
    # container until the authenticated web endpoint receives a request.
    (cd "$repository_root" && \
      LLMD_TOPOLOGY1_IMAGE="$runtime_image" \
      LLMD_TOPOLOGY1_CPU_IMAGE="$cpu_runtime_image" \
      "${modal[@]}" deploy "$modal_app")
    ;;
  logs)
    output="${2:-$root/artifacts/modal-live/modal.log}"
    mkdir -p "$(dirname "$output")"
    "${modal[@]}" app logs "$modal_app_name" --tail 1000 --timestamps \
      --show-function-id --show-container-id > "$output"
    printf 'Modal logs saved to %s\n' "$output"
    ;;
  run-live)
    run_id="$(date -u +%Y%m%d-%H%M%S)"
    output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/modal-live-$run_id}"
    mkdir -p "$output_dir"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" PYTHONPATH=. \
      python3 -m poc.modal_preflight --require-live \
      --output "$output_dir/config.json")
    "${modal[@]}" app logs "$modal_app_name" --tail 1 --timestamps \
      > "$output_dir/modal-preflight.log"
    "${modal[@]}" app logs "$modal_app_name" -f --timestamps \
      --show-function-id --show-container-id > "$output_dir/modal.log" 2>&1 &
    logger_pid=$!
    cleanup() {
      kill "$logger_pid" >/dev/null 2>&1 || true
      wait "$logger_pid" >/dev/null 2>&1 || true
      "${modal[@]}" app logs "$modal_app_name" --tail 1000 --timestamps \
        --show-function-id --show-container-id \
        > "$output_dir/modal-tail.log" 2>&1 || true
      if [[ ${TOPOLOGY2_STOP_MODAL_AFTER_RUN:-1} == 1 ]]; then
        "${modal[@]}" app stop "$modal_app_name" --yes \
          > "$output_dir/modal-stop.log" 2>&1 || true
      fi
    }
    trap cleanup EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.modal_warmup \
      --output "$output_dir/warmup.json")
    TOPOLOGY2_RESULTS_DIR="$output_dir" "$root/scripts/run-substrate.sh"
    cleanup
    trap - EXIT
    printf 'Live evidence saved to %s\n' "$output_dir"
    ;;
  run-performance)
    run_id="$(date -u +%Y%m%d-%H%M%S)"
    output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/modal-performance-$run_id}"
    mkdir -p "$output_dir"
    cp "$performance_config" "$output_dir/performance-config.json"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" PYTHONPATH=. \
      python3 -m poc.modal_preflight --require-live \
      --output "$output_dir/config.json")
    "${modal[@]}" app logs "$modal_app_name" --tail 1 --timestamps \
      > "$output_dir/modal-preflight.log"
    "${modal[@]}" app logs "$modal_app_name" -f --timestamps \
      --show-function-id --show-container-id > "$output_dir/modal.log" 2>&1 &
    logger_pid=$!
    cleanup() {
      kill "$logger_pid" >/dev/null 2>&1 || true
      wait "$logger_pid" >/dev/null 2>&1 || true
      "${modal[@]}" app logs "$modal_app_name" --tail 1000 --timestamps \
        --show-function-id --show-container-id \
        > "$output_dir/modal-tail.log" 2>&1 || true
      if [[ ${TOPOLOGY2_STOP_MODAL_AFTER_RUN:-1} == 1 ]]; then
        "${modal[@]}" app stop "$modal_app_name" --yes \
          > "$output_dir/modal-stop.log" 2>&1 || true
      fi
    }
    trap cleanup EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.modal_warmup \
      --output "$output_dir/warmup.json")
    (cd "$root" && PYTHONPATH=. python3 -m poc.performance_study \
      --phase discovery --output-dir "$output_dir")
    for _ in {1..10}; do
      if rg -q 'topology2_metric_sample' "$output_dir/modal.log"; then
        break
      fi
      sleep 1
    done
    rg -q 'topology2_metric_sample' "$output_dir/modal.log" || {
      printf 'Error: Modal metric discovery produced no structured samples\n' >&2
      exit 1
    }
    (cd "$root" && PYTHONPATH=. python3 -m poc.performance_study \
      --phase full --output-dir "$output_dir")
    TOPOLOGY2_RESULTS_DIR="$output_dir" \
      TOPOLOGY2_REPETITIONS="$(jq -r .lifecycle_repetitions "$performance_config")" \
      "$root/scripts/run-substrate.sh"
    cleanup
    trap - EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.metric_evidence \
      --log "$output_dir/modal.log" --output-dir "$output_dir/metrics")
    (cd "$root" && PYTHONPATH=. python3 -m poc.performance_report \
      --output-dir "$output_dir")
    printf 'Performance evidence saved to %s\n' "$output_dir"
    ;;
  run-reliability)
    run_id="$(date -u +%Y%m%d-%H%M%S)"
    output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/modal-reliability-$run_id}"
    mkdir -p "$output_dir"
    cp "$reliability_config" "$output_dir/reliability-config.json"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" PYTHONPATH=. \
      python3 -m poc.modal_preflight --require-live \
      --output "$output_dir/config.json")
    "${modal[@]}" app logs "$modal_app_name" --tail 1 --timestamps \
      > "$output_dir/modal-preflight.log"
    "${modal[@]}" app logs "$modal_app_name" -f --timestamps \
      --show-function-id --show-container-id > "$output_dir/modal.log" 2>&1 &
    logger_pid=$!
    cleanup() {
      kill "$logger_pid" >/dev/null 2>&1 || true
      wait "$logger_pid" >/dev/null 2>&1 || true
      "${modal[@]}" app logs "$modal_app_name" --tail 1000 --timestamps \
        --show-function-id --show-container-id \
        > "$output_dir/modal-tail.log" 2>&1 || true
      if [[ ${TOPOLOGY2_STOP_MODAL_AFTER_RUN:-1} == 1 ]]; then
        "${modal[@]}" app stop "$modal_app_name" --yes \
          > "$output_dir/modal-stop.log" 2>&1 || true
      fi
    }
    trap cleanup EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.modal_warmup \
      --output "$output_dir/warmup.json")
    for _ in {1..10}; do
      if rg -q 'topology2_metric_sample' "$output_dir/modal.log"; then
        break
      fi
      sleep 1
    done
    rg -q 'topology2_metric_sample' "$output_dir/modal.log" || {
      printf 'Error: Modal warmup produced no structured metric samples\n' >&2
      exit 1
    }
    (cd "$root" && PYTHONPATH=. python3 -m poc.reliability_study \
      --output-dir "$output_dir")
    cleanup
    trap - EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.metric_evidence \
      --log "$output_dir/modal.log" --output-dir "$output_dir/metrics")
    (cd "$root" && PYTHONPATH=. python3 -m poc.reliability_report \
      --output-dir "$output_dir")
    printf 'Reliability evidence saved to %s\n' "$output_dir"
    ;;
  run-kv-offload-arm)
    arm="${2:-}"
    [[ "$arm" == hbm-only || "$arm" == cpu-offload-prefetch ]] || {
      printf 'Error: arm must be hbm-only or cpu-offload-prefetch\n' >&2
      exit 2
    }
    run_id="$(date -u +%Y%m%d-%H%M%S)"
    output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/modal-kv-$arm-$run_id}"
    mkdir -p "$output_dir"
    cp "$kv_offload_config" "$output_dir/kv-offload-config.json"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" PYTHONPATH=. \
      python3 -m poc.modal_preflight --require-live \
      --output "$output_dir/config.json")
    "${modal[@]}" app logs "$modal_app_name" --tail 1 --timestamps \
      > "$output_dir/modal-preflight.log"
    "${modal[@]}" app logs "$modal_app_name" -f --timestamps \
      --show-function-id --show-container-id > "$output_dir/modal.log" 2>&1 &
    logger_pid=$!
    cleanup() {
      kill "$logger_pid" >/dev/null 2>&1 || true
      wait "$logger_pid" >/dev/null 2>&1 || true
      "${modal[@]}" app logs "$modal_app_name" --tail 1000 --timestamps \
        --show-function-id --show-container-id \
        > "$output_dir/modal-tail.log" 2>&1 || true
      if [[ ${TOPOLOGY2_STOP_MODAL_AFTER_RUN:-1} == 1 ]]; then
        "${modal[@]}" app stop "$modal_app_name" --yes \
          > "$output_dir/modal-stop.log" 2>&1 || true
      fi
    }
    trap cleanup EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.modal_warmup \
      --output "$output_dir/warmup.json")
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_offload_study \
      --arm "$arm" --output-dir "$output_dir")
    cleanup
    trap - EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.metric_evidence \
      --log "$output_dir/modal.log" --output-dir "$output_dir/metrics")
    printf 'KV offload arm evidence saved to %s\n' "$output_dir"
    ;;
  run-kv-screening)
    run_id="$(date -u +%Y%m%d-%H%M%S)"
    output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/modal-kv-screening-$run_id}"
    mkdir -p "$output_dir"
    cp "$kv_screening_config" "$output_dir/kv-screening-config.json"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" PYTHONPATH=. \
      python3 -m poc.modal_preflight --require-live \
      --output "$output_dir/config.json")
    "${modal[@]}" app logs "$modal_app_name" --tail 1 --timestamps \
      > "$output_dir/modal-preflight.log"
    "${modal[@]}" app logs "$modal_app_name" -f --timestamps \
      --show-function-id --show-container-id > "$output_dir/modal.log" 2>&1 &
    logger_pid=$!
    cleanup() {
      kill "$logger_pid" >/dev/null 2>&1 || true
      wait "$logger_pid" >/dev/null 2>&1 || true
      "${modal[@]}" app logs "$modal_app_name" --tail 1000 --timestamps \
        --show-function-id --show-container-id \
        > "$output_dir/modal-tail.log" 2>&1 || true
      if [[ ${TOPOLOGY2_STOP_MODAL_AFTER_RUN:-1} == 1 ]]; then
        "${modal[@]}" app stop "$modal_app_name" --yes \
          > "$output_dir/modal-stop.log" 2>&1 || true
      fi
    }
    trap cleanup EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.modal_warmup \
      --output "$output_dir/warmup.json")
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_screening_study \
      --output-dir "$output_dir")
    cleanup
    trap - EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.metric_evidence \
      --log "$output_dir/modal.log" --output-dir "$output_dir/metrics")
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_screening_report \
      --output-dir "$output_dir")
    printf 'KV screening evidence saved to %s\n' "$output_dir"
    ;;
  run-kv-retention-point)
    session_count="${2:-}"
    jq -e --argjson count "$session_count" \
      '.session_count_points | index($count) != null' "$kv_retention_config" \
      >/dev/null || {
        printf 'Error: session count must be one of 1, 4, 8, 12, or 16\n' >&2
        exit 2
      }
    run_id="$(date -u +%Y%m%d-%H%M%S)"
    output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/modal-kv-retention-${session_count}-$run_id}"
    mkdir -p "$output_dir"
    cp "$kv_retention_config" "$output_dir/kv-retention-config.json"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" PYTHONPATH=. \
      python3 -m poc.modal_preflight --require-live \
      --output "$output_dir/config.json")
    "${modal[@]}" app logs "$modal_app_name" --tail 1 --timestamps \
      > "$output_dir/modal-preflight.log"
    "${modal[@]}" app logs "$modal_app_name" -f --timestamps \
      --show-function-id --show-container-id > "$output_dir/modal.log" 2>&1 &
    logger_pid=$!
    cleanup() {
      kill "$logger_pid" >/dev/null 2>&1 || true
      wait "$logger_pid" >/dev/null 2>&1 || true
      "${modal[@]}" app logs "$modal_app_name" --tail 1000 --timestamps \
        --show-function-id --show-container-id \
        > "$output_dir/modal-tail.log" 2>&1 || true
      if [[ ${TOPOLOGY2_STOP_MODAL_AFTER_RUN:-1} == 1 ]]; then
        "${modal[@]}" app stop "$modal_app_name" --yes \
          > "$output_dir/modal-stop.log" 2>&1 || true
      fi
    }
    trap cleanup EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.modal_warmup \
      --output "$output_dir/warmup.json")
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_retention_study \
      --session-count "$session_count" --output-dir "$output_dir")
    cleanup
    trap - EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.metric_evidence \
      --log "$output_dir/modal.log" --output-dir "$output_dir/metrics")
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_retention_report \
      --output-dir "$output_dir")
    printf 'KV retention evidence saved to %s\n' "$output_dir"
    ;;
  run-kv-tier-validation)
    lifecycle_index="${2:-}"
    [[ "$lifecycle_index" == 1 || "$lifecycle_index" == 2 ]] || {
      printf 'Error: lifecycle index must be 1 or 2\n' >&2
      exit 2
    }
    [[ ${TOPOLOGY2_STOP_MODAL_AFTER_RUN:-1} == 1 ]] || {
      printf 'Error: tier validation requires app stop for bounded cost accounting\n' >&2
      exit 2
    }
    run_id="$(date -u +%Y%m%d-%H%M%S)"
    output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/modal-kv-tier-validation-${lifecycle_index}-$run_id}"
    mkdir -p "$output_dir"
    cp "$kv_tier_validation_config" "$output_dir/kv-tier-validation-config.json"
    tier_function_timeout="$(jq -r .cost.maximum_gpu_seconds_per_lifecycle \
      "$kv_tier_validation_config")"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" \
      TOPOLOGY2_FUNCTION_TIMEOUT_SECONDS="$tier_function_timeout" PYTHONPATH=. \
      python3 -m poc.modal_preflight --require-live \
      --output "$output_dir/config.json")
    function_ref="$modal_app_name/serve_topology1_offload_24g"
    "${modal[@]}" app list --json > "$output_dir/modal-app-state-before.json"
    "${modal[@]}" environment billing report main --for today \
      --resolution h --show-resources --json \
      > "$output_dir/modal-billing-before.json" \
      2> "$output_dir/modal-billing-before.err" || true
    "${modal[@]}" function info "$function_ref" --json \
      > "$output_dir/modal-function-info.json"
    function_id="$(jq -er '.object_id | select(startswith("fu-"))' \
      "$output_dir/modal-function-info.json")"
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_tier_runtime_preflight \
      --function-info "$output_dir/modal-function-info.json" \
      --output "$output_dir/deployment-preflight.json")
    "${modal[@]}" function logs "$function_ref" --tail 1 --timestamps \
      > "$output_dir/modal-preflight.log"
    "${modal[@]}" function logs "$function_ref" -f --timestamps \
      --show-function-id --show-container-id > "$output_dir/modal.log" 2>&1 &
    logger_pid=$!
    gpu_started_epoch=0
    gpu_started_iso=""
    watchdog_pid=0
    cleanup_done=0
    export_provider_evidence() {
      local output_path="$1"
      local error_path="$2"
      shift 2
      for _ in {1..3}; do
        if "${modal[@]}" "$@" > "$output_path" 2> "$error_path"; then
          return 0
        fi
        sleep 2
      done
      return 0
    }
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
      stop_status=0
      if [[ -f "$output_dir/gpu-watchdog-stop-succeeded" ]]; then
        cp "$output_dir/gpu-watchdog-stop.log" "$output_dir/modal-stop.log"
      else
        "${modal[@]}" app stop "$modal_app_name" --yes \
          > "$output_dir/modal-stop.log" 2>&1 || stop_status=$?
      fi
      "${modal[@]}" app list --json \
        > "$output_dir/modal-app-state-after.json" 2>/dev/null || true
      "${modal[@]}" environment billing report main --for today \
        --resolution h --show-resources --json \
        > "$output_dir/modal-billing-after.json" \
        2> "$output_dir/modal-billing-after.err" || true
      if [[ "$gpu_started_epoch" != 0 ]]; then
        gpu_stopped_epoch="$(date -u +%s)"
        gpu_stopped_iso="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        watchdog_triggered=false
        if [[ -f "$output_dir/gpu-watchdog-triggered" ]]; then
          watchdog_triggered=true
        fi
        jq -n \
          --arg started_at "$gpu_started_iso" \
          --arg stopped_at "$gpu_stopped_iso" \
          --argjson started_epoch "$gpu_started_epoch" \
          --argjson stopped_epoch "$gpu_stopped_epoch" \
          --argjson stop_status "$stop_status" \
          --argjson watchdog_triggered "$watchdog_triggered" \
          '{schema_version: 1, basis: "client wall-clock from request that triggers GPU allocation through app-stop completion, rounded up one second", started_at: $started_at, stopped_at: $stopped_at, started_epoch: $started_epoch, stopped_epoch: $stopped_epoch, upper_bound_seconds: (1 + $stopped_epoch - $started_epoch), app_stop_status: $stop_status, watchdog_triggered: $watchdog_triggered}' \
          > "$output_dir/gpu-window.json"
        export_provider_evidence \
          "$output_dir/modal-function-calls.json" \
          "$output_dir/modal-function-calls.err" \
          function calls "$function_id" \
          --since "$gpu_started_iso" --until "$gpu_stopped_iso" --json
        export_provider_evidence \
          "$output_dir/modal-function-stats.json" \
          "$output_dir/modal-function-stats.err" \
          function stats "$function_id" \
          --since "$gpu_started_iso" --until "$gpu_stopped_iso" --json
        export_provider_evidence \
          "$output_dir/modal-function-metrics.json" \
          "$output_dir/modal-function-metrics.err" \
          function metrics "$function_id" \
          --group containers --group cpu --group memory --group gpu \
          --since "$gpu_started_iso" --until "$gpu_stopped_iso" \
          --bucket-size 1m --json
      fi
      return "$stop_status"
    }
    trap cleanup EXIT
    gpu_started_epoch="$(date -u +%s)"
    gpu_started_iso="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    maximum_gpu_seconds="$tier_function_timeout"
    (
      sleep "$maximum_gpu_seconds"
      touch "$output_dir/gpu-watchdog-triggered"
      if "${modal[@]}" app stop "$modal_app_name" --yes \
        > "$output_dir/gpu-watchdog-stop.log" 2>&1; then
        touch "$output_dir/gpu-watchdog-stop-succeeded"
      else
        touch "$output_dir/gpu-watchdog-stop-failed"
      fi
    ) &
    watchdog_pid=$!
    (cd "$root" && PYTHONPATH=. python3 -m poc.modal_warmup \
      --output "$output_dir/warmup.json")
    for _ in {1..30}; do
      metric_samples="$(rg -c 'topology2_metric_sample' "$output_dir/modal.log" || true)"
      if [[ "$metric_samples" -ge 2 ]] && \
        rg -q 'topology1_endpoint_ready' "$output_dir/modal.log"; then
        break
      fi
      sleep 1
    done
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_tier_runtime_preflight \
      --log "$output_dir/modal.log" \
      --output "$output_dir/runtime-preflight.json")
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_tier_validation_study \
      --lifecycle-index "$lifecycle_index" --output-dir "$output_dir")
    cleanup
    trap - EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.metric_evidence \
      --log "$output_dir/modal.log" --output-dir "$output_dir/metrics")
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_tier_validation_report \
      --output-dir "$output_dir")
    (cd "$root" && PYTHONPATH=. python3 -m poc.rca_report \
      --root "$output_dir" --output "$output_dir/rca-report.json")
    (cd "$root" && PYTHONPATH=. python3 -m poc.evidence_bundle \
      --source "$output_dir" --destination "$output_dir/publishable")
    printf 'KV tier validation evidence saved to %s\n' "$output_dir"
    ;;
  *)
    printf 'Usage: %s {config|preflight|status|stage|probe-runtime|deploy|deploy-cpu|logs|run-live|run-performance|run-reliability|run-kv-offload-arm ARM|run-kv-screening|run-kv-retention-point SESSION_COUNT|run-kv-tier-validation LIFECYCLE_INDEX}\n' "$0" >&2
    printf 'The default reuses the proven immutable Topology 1 GPU runtime. Set TOPOLOGY2_MODAL_IMAGE or TOPOLOGY2_MODAL_CPU_IMAGE only to signed GitHub-built digests.\n' >&2
    exit 2
    ;;
esac

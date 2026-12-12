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
modal=(uvx --from modal modal)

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
    run_id="$(date -u +%Y%m%d-%H%M%S)"
    output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/modal-kv-tier-validation-${lifecycle_index}-$run_id}"
    mkdir -p "$output_dir"
    cp "$kv_tier_validation_config" "$output_dir/kv-tier-validation-config.json"
    (cd "$root" && TOPOLOGY2_MODAL_IMAGE="$runtime_image" PYTHONPATH=. \
      python3 -m poc.modal_preflight --require-live \
      --output "$output_dir/config.json")
    "${modal[@]}" app list --json > "$output_dir/modal-app-state-before.json"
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
      "${modal[@]}" app list --json \
        > "$output_dir/modal-app-state-after.json" 2>/dev/null || true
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
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_tier_validation_study \
      --lifecycle-index "$lifecycle_index" --output-dir "$output_dir")
    cleanup
    trap - EXIT
    (cd "$root" && PYTHONPATH=. python3 -m poc.metric_evidence \
      --log "$output_dir/modal.log" --output-dir "$output_dir/metrics")
    (cd "$root" && PYTHONPATH=. python3 -m poc.kv_tier_validation_report \
      --output-dir "$output_dir")
    printf 'KV tier validation evidence saved to %s\n' "$output_dir"
    ;;
  *)
    printf 'Usage: %s {config|preflight|status|stage|deploy|deploy-cpu|logs|run-live|run-performance|run-reliability|run-kv-offload-arm ARM|run-kv-screening|run-kv-retention-point SESSION_COUNT|run-kv-tier-validation LIFECYCLE_INDEX}\n' "$0" >&2
    printf 'The default reuses the proven immutable Topology 1 GPU runtime. Set TOPOLOGY2_MODAL_IMAGE or TOPOLOGY2_MODAL_CPU_IMAGE only to signed GitHub-built digests.\n' >&2
    exit 2
    ;;
esac

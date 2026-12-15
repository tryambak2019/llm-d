#!/usr/bin/env bash
# One explicitly authorized, bounded Topology-2 lifecycle. This is never CI-run.

set -euo pipefail

readonly root="$(cd "$(dirname "$0")/.." && pwd)"
readonly config="$root/topology2-gpu-config.json"
readonly integrated="${TOPOLOGY2_INTEGRATED_PREFLIGHT_REPORT:-}"
readonly llmd_source="${LLMD_SOURCE_ROOT:-}"
readonly router_source="${ROUTER_ROOT:-}"
readonly substrate_source="${SUBSTRATE_ROOT:-}"
readonly qualification="$root/cpu-gate/qualification-report.json"
readonly output_dir="${TOPOLOGY2_RESULTS_DIR:-$root/artifacts/topology2-gpu-$(date -u +%Y%m%d-%H%M%S)}"
readonly context="$(jq -r .kubernetes_context "$config")"
readonly namespace="$(jq -r .namespace "$config")"
readonly app_base="$(jq -r .app "$config")"
readonly app_name="$app_base-$(date -u +%Y%m%d-%H%M%S)-$$"
readonly function="$(jq -r .function "$config")"
readonly function_ref="$app_name/$function"
readonly bridge_image="$(jq -r .bridge_image "$config")"
readonly runtime_image="$(jq -r .runtime_image "$config")"
readonly max_gpu_seconds="$(jq -r .bounds.maximum_gpu_seconds "$config")"
readonly actor_name="$(jq -r .actor.name "$config")"
readonly actor_uid="$(jq -r .actor.uid "$config")"
readonly atespace="$(jq -r .actor.atespace "$config")"
readonly model="$(jq -r .model "$config")"
readonly ate_cli="${ATE_CLI:-$root/.local/bin/kubectl-ate}"
modal=(uvx --from modal==1.7.0 modal)

app_id=""
function_endpoint=""
logger_pid=""
watchdog_pid=""
port_forward_pid=""
workload_pid=""
token_file=""
gpu_started_epoch=0
gpu_started_iso=""
finalized=0
current_phase="initialization"
last_completed_phase="none"
billing_before_status=99

start_phase() { current_phase="$1"; }
complete_phase() { last_completed_phase="$1"; current_phase="between_phases"; }

write_not_started() {
  local path="$1" stage="$2"
  [[ -e "$path" ]] || jq -n --arg stage "$stage" \
    '{schema_version:1,stage:$stage,status:"not_started",errors:[],checks:{},credentials_recorded:false}' >"$path"
  chmod 600 "$path"
}

finalize() {
  local original_status=$?
  local failed_phase="$current_phase"
  [[ "$finalized" == 0 ]] || return "$original_status"
  finalized=1
  set +e
  [[ -z "$watchdog_pid" ]] || { kill "$watchdog_pid" 2>/dev/null; wait "$watchdog_pid" 2>/dev/null; }
  [[ -z "$workload_pid" ]] || { kill "$workload_pid" 2>/dev/null; wait "$workload_pid" 2>/dev/null; }
  [[ -z "$logger_pid" ]] || { kill "$logger_pid" 2>/dev/null; wait "$logger_pid" 2>/dev/null; }
  [[ -z "$port_forward_pid" ]] || { kill "$port_forward_pid" 2>/dev/null; wait "$port_forward_pid" 2>/dev/null; }
  if [[ -n "$app_id" ]]; then
    "${modal[@]}" function logs "$function_ref" --tail 1000 --timestamps \
      --show-function-id --show-container-id >"$output_dir/modal-tail.local.log" 2>&1
    "${modal[@]}" app stop "$app_id" --yes >"$output_dir/modal-stop.local.log" 2>&1
  fi
  kubectl --context "$context" -n "$namespace" get pods -l app.kubernetes.io/component=gpu-bridge -o json >"$output_dir/bridge-kubernetes-before-delete.local.json" 2>/dev/null
  kubectl --context "$context" -n "$namespace" get events -o json >"$output_dir/bridge-events.local.json" 2>/dev/null
  if [[ ! -f "$output_dir/bridge.local.log" ]]; then
    kubectl --context "$context" -n "$namespace" logs deployment/topology2-gpu-bridge >"$output_dir/bridge.local.log" 2>&1
  fi
  kubectl --context "$context" -n "$namespace" delete deployment topology2-gpu-bridge --ignore-not-found=true >/dev/null 2>&1
  kubectl --context "$context" -n "$namespace" delete secret topology2-gpu-bridge-auth --ignore-not-found=true >/dev/null 2>&1
  [[ -z "$token_file" ]] || rm -f "$token_file"
  kubectl --context "$context" -n "$namespace" scale deployment topology2-inference-sim --replicas=1 >/dev/null 2>&1
  kubectl --context "$context" -n "$namespace" rollout status deployment/topology2-inference-sim --timeout=90s >/dev/null 2>&1

  if [[ -n "$app_id" ]]; then
    for _ in {1..30}; do
      "${modal[@]}" app list --json >"$output_dir/modal-app-state-after.local.json" 2>/dev/null
      "${modal[@]}" container list --app-id "$app_id" --json >"$output_dir/modal-containers-after.local.json" 2>/dev/null
      bridge_present=false
      kubectl --context "$context" -n "$namespace" get deployment topology2-gpu-bridge >/dev/null 2>&1 && bridge_present=true
      lifecycle=(python3 -m poc.topology2_gpu_lifecycle --config "$config" --output "$output_dir/cleanup-report.json" cleanup --apps "$output_dir/modal-app-state-after.local.json" --containers "$output_dir/modal-containers-after.local.json" --app-id "$app_id")
      [[ "$bridge_present" == false ]] || lifecycle+=(--bridge-present)
      (cd "$root" && PYTHONPATH=. "${lifecycle[@]}") >/dev/null 2>&1 && break
      sleep 2
    done
  else
    jq -n '{schema_version:1,stage:"topology2-gpu-cleanup",status:"passed",errors:[],checks:{app_stopped:true,zero_gpu_containers:true,bridge_deleted:true},credentials_recorded:false}' >"$output_dir/cleanup-report.json"
  fi
  calls_status=99; stats_status=99; metrics_status=99; billing_after_status=99
  stopped_iso="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  if [[ -n "$app_id" && "$gpu_started_epoch" != 0 ]]; then
    "${modal[@]}" function calls "$function_ref" --since "$gpu_started_iso" --until "$stopped_iso" --json >"$output_dir/modal-function-calls.local.json" 2>"$output_dir/modal-function-calls.local.err"
    calls_status=$?
    "${modal[@]}" function stats "$function_ref" --since "$gpu_started_iso" --until "$stopped_iso" --json >"$output_dir/modal-function-stats.local.json" 2>"$output_dir/modal-function-stats.local.err"
    stats_status=$?
    "${modal[@]}" function metrics "$function_ref" --group containers --group cpu --group memory --group gpu --since "$gpu_started_iso" --until "$stopped_iso" --bucket-size 1m --json >"$output_dir/modal-function-metrics.local.json" 2>"$output_dir/modal-function-metrics.local.err"
    metrics_status=$?
  fi
  "${modal[@]}" environment billing report main --for today --resolution h --show-resources --json >"$output_dir/modal-billing-after.local.json" 2>"$output_dir/modal-billing-after.local.err"
  billing_after_status=$?
  jq -n --argjson calls "$calls_status" --argjson stats "$stats_status" --argjson metrics "$metrics_status" --argjson before "$billing_before_status" --argjson after "$billing_after_status" \
    '{schema_version:1,stage:"topology2-modal-provider-collection",status:(if ($calls==0 and $stats==0 and $metrics==0 and $before==0 and $after==0) then "passed" else "failed" end),errors:[],checks:{function_calls:($calls==0),function_stats:($stats==0),function_metrics:($metrics==0),billing_before:($before==0),billing_after:($after==0)},credentials_recorded:false}' >"$output_dir/provider-collection.json"
  if [[ "$gpu_started_epoch" != 0 ]]; then
    stopped_epoch="$(date -u +%s)"
    jq -n --arg started_at "$gpu_started_iso" --argjson start "$gpu_started_epoch" --argjson stop "$stopped_epoch" --argjson bound "$max_gpu_seconds" \
      '{schema_version:1,stage:"topology2-gpu-window",status:(if (1+$stop-$start)<=$bound then "passed" else "failed" end),errors:(if (1+$stop-$start)<=$bound then [] else ["gpu_time_bound_exceeded"] end),started_at:$started_at,upper_bound_seconds:(1+$stop-$start),configured_watchdog_seconds:$bound,credentials_recorded:false}' >"$output_dir/gpu-window.json"
  else
    write_not_started "$output_dir/gpu-window.json" topology2-gpu-window
  fi
  write_not_started "$output_dir/deployment-report.json" topology2-gpu-deployment
  write_not_started "$output_dir/runtime-identity.json" topology2-gpu-runtime-identity
  write_not_started "$output_dir/signal-report.json" topology2-gpu-cross-plane-signals
  write_not_started "$output_dir/workload-report.json" topology2-gpu-bounded-tool-lifecycle
  if [[ "$original_status" == 0 ]]; then run_status=passed; else run_status=failed; fi
  jq -n --arg status "$run_status" --arg phase "$failed_phase" --arg completed "$last_completed_phase" --argjson exit_code "$original_status" \
    '{schema_version:1,stage:"topology2-gpu-run-state",status:$status,errors:(if $exit_code==0 then [] else ["runner_nonzero_exit"] end),exit_code:$exit_code,current_phase:$phase,last_completed_phase:$completed,credentials_recorded:false}' >"$output_dir/run-state.json"
  (cd "$root" && PYTHONPATH=. python3 -m poc.topology2_gpu_observability --root "$output_dir" --config "$config") >/dev/null 2>&1
  (cd "$root" && PYTHONPATH=. python3 -m poc.topology2_gpu_rca --root "$output_dir" --output "$output_dir/rca-report.json") >/dev/null 2>&1
  publish="$output_dir/publishable"
  if [[ -e "$publish" ]]; then publish="$output_dir/publishable-final"; fi
  (cd "$root" && PYTHONPATH=. python3 -m poc.topology2_gpu_evidence --source "$output_dir" --destination "$publish" --config "$config") >/dev/null 2>&1
  chmod 700 "$output_dir" "$publish" 2>/dev/null
  return "$original_status"
}
trap finalize EXIT INT TERM
mkdir -p "$output_dir"; chmod 700 "$output_dir"

for command in base64 curl go jq kubectl rg uvx; do command -v "$command" >/dev/null || { echo "missing command: $command" >&2; exit 2; }; done
[[ "${TOPOLOGY2_GPU_RUN_AUTHORIZED:-}" == one-topology2-gpu-lifecycle ]] || { echo "explicit GPU authorization missing" >&2; exit 2; }
[[ "${TOPOLOGY2_PROVIDER_BUDGET_CONFIRMED:-}" == yes ]] || { echo "provider budget confirmation missing" >&2; exit 2; }
[[ -n "${MODAL_KEY:-}" && -n "${MODAL_SECRET:-}" ]] || { echo "disposable Modal credential missing" >&2; exit 2; }
for value in "$integrated" "$llmd_source" "$router_source" "$substrate_source"; do [[ -n "$value" ]] || { echo "source/preflight path missing" >&2; exit 2; }; done
[[ -x "$ate_cli" ]] || { echo "kubectl-ate is not executable: $ate_cli" >&2; exit 2; }
start_phase authorization
(cd "$root" && PYTHONPATH=. python3 -m poc.topology2_gpu_authorization \
  --config "$config" --integrated-report "$integrated" --qualification-report "$qualification" \
  --llmd-source "$llmd_source" --router-source "$router_source" --substrate-source "$substrate_source" \
  --output "$output_dir/authorization-report.json")
complete_phase authorization

# Re-run the deployed CPU gate immediately before any provider deployment.
start_phase cpu_gate
ROUTER_ROOT="$router_source" SUBSTRATE_ROOT="$substrate_source" "$root/cpu-gate/run-gate.sh" >"$output_dir/cpu-gate.local.json"
complete_phase cpu_gate

start_phase provider_baseline
if "${modal[@]}" environment billing report main --for today --resolution h --show-resources --json >"$output_dir/modal-billing-before.local.json" 2>"$output_dir/modal-billing-before.local.err"; then
  billing_before_status=0
else
  billing_before_status=$?
fi
[[ "$billing_before_status" == 0 ]]
complete_phase provider_baseline

start_phase deployment
TOPOLOGY2_GPU_APP_NAME="$app_name" TOPOLOGY2_GPU_RUNTIME_IMAGE="$runtime_image" \
  "${modal[@]}" deploy "$root/modal_topology2.py" >"$output_dir/modal-deploy.local.log" 2>&1
"${modal[@]}" function info "$function_ref" --json >"$output_dir/modal-function-info.local.json"
app_id="$(jq -er '.app_id | select(startswith("ap-"))' "$output_dir/modal-function-info.local.json")"
function_endpoint="$(jq -er '.web_info.web_url | select(startswith("https://"))' "$output_dir/modal-function-info.local.json")"
"${modal[@]}" app list --json >"$output_dir/modal-app-state-deployed.local.json"
"${modal[@]}" container list --app-id "$app_id" --json >"$output_dir/modal-containers-deployed.local.json"
(cd "$root" && PYTHONPATH=. python3 -m poc.topology2_gpu_lifecycle --config "$config" --output "$output_dir/deployment-report.json" deployment \
  --function "$output_dir/modal-function-info.local.json" --apps "$output_dir/modal-app-state-deployed.local.json" --containers "$output_dir/modal-containers-deployed.local.json")
complete_phase deployment

start_phase bridge_setup
"${modal[@]}" function logs "$function_ref" -f --timestamps --show-function-id --show-container-id >"$output_dir/modal.local.log" 2>&1 &
logger_pid=$!

kubectl --context "$context" -n "$namespace" create secret generic topology2-gpu-bridge-auth \
  --from-literal=MODAL_KEY="$MODAL_KEY" --from-literal=MODAL_SECRET="$MODAL_SECRET" --dry-run=client -o json | \
  kubectl --context "$context" apply -f - >/dev/null
jq -n --arg namespace "$namespace" --arg image "$bridge_image" --arg upstream "$function_endpoint" '
{apiVersion:"apps/v1",kind:"Deployment",metadata:{name:"topology2-gpu-bridge",namespace:$namespace},spec:{replicas:0,selector:{matchLabels:{"app.kubernetes.io/component":"gpu-bridge"}},template:{metadata:{labels:{"app.kubernetes.io/name":"topology2-inference-sim","app.kubernetes.io/component":"gpu-bridge"}},spec:{containers:[{name:"bridge",image:$image,imagePullPolicy:"IfNotPresent",ports:[{name:"http",containerPort:8000}],env:[{name:"TOPOLOGY2_UPSTREAM",value:$upstream},{name:"MODAL_KEY",valueFrom:{secretKeyRef:{name:"topology2-gpu-bridge-auth",key:"MODAL_KEY"}}},{name:"MODAL_SECRET",valueFrom:{secretKeyRef:{name:"topology2-gpu-bridge-auth",key:"MODAL_SECRET"}}}],readinessProbe:{httpGet:{path:"/health/ready",port:"http"},periodSeconds:1},securityContext:{allowPrivilegeEscalation:false,readOnlyRootFilesystem:true,runAsNonRoot:true,capabilities:{drop:["ALL"]}}}]}}}}' | kubectl --context "$context" apply -f - >/dev/null

kubectl --context "$context" -n "$namespace" scale deployment topology2-inference-sim --replicas=0
kubectl --context "$context" -n "$namespace" wait --for=delete pod -l app.kubernetes.io/name=topology2-inference-sim --timeout=60s
start_logs="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
kubectl --context "$context" -n "$namespace" port-forward svc/topology2-cpu-gate-epp 18082:8081 19091:9090 >"$output_dir/router-port-forward.local.log" 2>&1 &
port_forward_pid=$!
for _ in {1..30}; do curl -fsS http://127.0.0.1:19091/metrics >/dev/null 2>&1 && break; sleep 1; done
curl -fsS http://127.0.0.1:19091/metrics >/dev/null
curl -fsS http://127.0.0.1:19091/metrics >"$output_dir/router-metrics-before.local.prom"
complete_phase bridge_setup

token_file="$output_dir/actor-token.local"
kubectl --context "$context" -n ate-system get secret actor-id-jwt-pool -o jsonpath='{.data.pool}' | base64 -d | \
  (cd "$substrate_source" && GOCACHE="$output_dir/go-cache.local" go run ./hack/topology2-smoke-token -atespace "$atespace" -actor "$actor_name" -uid "$actor_uid") >"$token_file"
chmod 600 "$token_file"

gpu_started_epoch="$(date -u +%s)"; gpu_started_iso="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
( sleep "$max_gpu_seconds"; "${modal[@]}" app stop "$app_id" --yes >"$output_dir/watchdog-stop.local.log" 2>&1; touch "$output_dir/watchdog-triggered.local" ) &
watchdog_pid=$!
start_phase gpu_workload
correlation_id="$app_name-lifecycle"
(cd "$root" && PYTHONPATH=. python3 -m poc.topology2_gpu_workload --output-dir "$output_dir" --output "$output_dir/workload-report.json" \
  --base-url http://127.0.0.1:18082 --model "$model" --token-file "$token_file" --atespace "$atespace" --actor "$actor_name" --actor-uid "$actor_uid" \
  --ate-cli "$ate_cli" --context "$context" --timeout "$(jq -r .bounds.request_timeout_seconds "$config")" --correlation-id "$correlation_id") &
workload_pid=$!
sleep 2
kubectl --context "$context" -n "$namespace" scale deployment topology2-gpu-bridge --replicas=1
kubectl --context "$context" -n "$namespace" rollout status deployment/topology2-gpu-bridge --timeout=10m
wait "$workload_pid"; workload_pid=""
kubectl --context "$context" -n "$namespace" logs deployment/topology2-gpu-bridge >"$output_dir/bridge.local.log"
bridge_requests="$(rg -c '"event": "topology2_gpu_bridge_request"' "$output_dir/bridge.local.log")"
maximum_requests="$(jq -r .bounds.maximum_requests "$config")"
jq --argjson observed "$bridge_requests" --argjson maximum "$maximum_requests" \
  '.observed_bridge_requests=$observed | .maximum_requests=$maximum |
   .checks.request_bound=($observed > 0 and $observed <= $maximum) |
   if .checks.request_bound then . else .status="failed" | .errors += ["request_bound"] end' \
  "$output_dir/workload-report.json" >"$output_dir/workload-report.tmp"
mv "$output_dir/workload-report.tmp" "$output_dir/workload-report.json"
chmod 600 "$output_dir/workload-report.json"
jq -e '.status == "passed"' "$output_dir/workload-report.json" >/dev/null
curl -fsS http://127.0.0.1:19091/metrics >"$output_dir/router-metrics-after.local.prom"
complete_phase gpu_workload

start_phase cross_plane_validation
for pod in $(kubectl --context "$context" -n ate-system get pods -l app=ate-api-server -o name); do
  kubectl --context "$context" -n ate-system logs "$pod" -c ate-api-server --since-time="$start_logs"
done | jq -c "select(.method==\"/substrate.ateapi.v1.Control/ApplyTopology2Signal\" and .req.actor_uid==\"$actor_uid\")" >"$output_dir/signals.local.jsonl"
correlation_sha256="$(jq -er .correlation_sha256 "$output_dir/workload-report.json")"
(cd "$root" && PYTHONPATH=. python3 -m poc.topology2_gpu_lifecycle --config "$config" --output "$output_dir/signal-report.json" signals --logs "$output_dir/signals.local.jsonl" --correlation-sha256 "$correlation_sha256")
sleep 2
"${modal[@]}" function logs "$function_ref" --tail 1000 --timestamps --show-function-id --show-container-id >"$output_dir/modal-tail.local.log" 2>&1
(cd "$root" && PYTHONPATH=. python3 -m poc.topology2_gpu_lifecycle --config "$config" --output "$output_dir/runtime-identity.json" runtime --logs "$output_dir/modal.local.log" "$output_dir/modal-tail.local.log")
complete_phase cross_plane_validation
start_phase finalization
finalize
trap - EXIT INT TERM
jq -e '.status == "passed"' "$output_dir/rca-report.json" >/dev/null
echo "Topology-2 GPU evidence saved to $output_dir"

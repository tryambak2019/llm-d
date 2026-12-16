#!/usr/bin/env bash
set -euo pipefail

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
LOCK="$HERE/deployment-lock.json"
: "${ROUTER_ROOT:?set ROUTER_ROOT to the llm-d-router checkout}"
: "${SUBSTRATE_ROOT:?set SUBSTRATE_ROOT to the Substrate checkout}"

for command in base64 curl go helm jq kubectl rg; do
  command -v "$command" >/dev/null || { echo "missing command: $command" >&2; exit 2; }
done

CONTEXT=$(jq -r .kubernetes_context "$LOCK")
NAMESPACE=$(jq -r .namespace "$LOCK")
ATESPACE=$(jq -r .actor.atespace "$LOCK")
ACTOR=$(jq -r .actor.name "$LOCK")
ACTOR_UID=$(jq -r .actor.uid "$LOCK")
PRINCIPAL="spiffe://cluster.local/ns/$NAMESPACE/sa/topology2-cpu-gate-epp"
PRINCIPAL_MEMBER="user:$PRINCIPAL"
NATIVE_ROUTER_PRINCIPAL="spiffe://cluster.local/ns/ate-system/sa/atenet-router"
TEMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/topology2-cpu-gate.XXXXXX")
PF_PID=""

ate() {
  (cd "$SUBSTRATE_ROOT" && GOCACHE="$TEMP_DIR/go-cache" go run ./cmd/kubectl-ate --context "$CONTEXT" "$@")
}

cleanup() {
  kubectl --context "$CONTEXT" -n "$NAMESPACE" scale deployment topology2-inference-sim --replicas=1 >/dev/null 2>&1 || true
  if [[ -n "$PF_PID" ]]; then kill "$PF_PID" >/dev/null 2>&1 || true; fi
}
trap cleanup EXIT INT TERM

GPU_COUNT=$(kubectl --context "$CONTEXT" get nodes -o json | jq '[.items[].status.allocatable["nvidia.com/gpu"] // "0" | tonumber] | add')
[[ "$GPU_COUNT" == "0" ]] || { echo "refusing GPU-capable cluster: $GPU_COUNT GPUs allocatable" >&2; exit 1; }

ATE_ARGS=$(kubectl --context "$CONTEXT" -n ate-system get deployment ate-api-server -o json | jq -r '.spec.template.spec.containers[] | select(.name=="ate-api-server") | .args[]')
rg -Fq -- "--ingress-router-spiffe-id=$PRINCIPAL" <<<"$ATE_ARGS" || { echo "ate-api does not authorize $PRINCIPAL" >&2; exit 1; }
rg -Fq -- "--ingress-router-spiffe-id=$NATIVE_ROUTER_PRINCIPAL" <<<"$ATE_ARGS" || { echo "ate-api does not authorize $NATIVE_ROUTER_PRINCIPAL" >&2; exit 1; }
kubectl --context "$CONTEXT" -n ate-system rollout status deployment/atenet-router --timeout=90s >/dev/null

kubectl --context "$CONTEXT" create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl --context "$CONTEXT" apply -f -
kubectl --context "$CONTEXT" label namespace "$NAMESPACE" ate.dev/api-access=true --overwrite
JWKS=$(kubectl --context "$CONTEXT" get --raw '/api/v1/namespaces/ate-system/services/https:idp:443/proxy/openid/v1/jwks')
kubectl --context "$CONTEXT" -n "$NAMESPACE" create configmap topology2-actor-jwks \
  --from-literal=jwks.json="$JWKS" --dry-run=client -o yaml | kubectl --context "$CONTEXT" apply -f -
kubectl --context "$CONTEXT" -n "$NAMESPACE" apply -f "$HERE/inference-sim.yaml"

if POLICY=$(ate get access-policy -a "$ATESPACE" -o json 2>/dev/null); then
  jq -e --arg member "$PRINCIPAL_MEMBER" '
    any(.bindings[]?; .role == "viewer" and any(.members[]?; . == $member))
  ' <<<"$POLICY" >/dev/null || {
    echo "existing $ATESPACE access policy does not grant viewer to $PRINCIPAL_MEMBER" >&2
    exit 1
  }
else
  ate create access-policy -a "$ATESPACE" -f "$HERE/access-policy.yaml" >/dev/null
fi

helm --kube-context "$CONTEXT" upgrade --install topology2-cpu-gate \
  "$ROUTER_ROOT/config/charts/llm-d-router-standalone" -n "$NAMESPACE" -f "$HERE/values.yaml" --wait --timeout 3m
kubectl --context "$CONTEXT" -n "$NAMESPACE" rollout restart deployment/topology2-cpu-gate-epp >/dev/null
kubectl --context "$CONTEXT" -n "$NAMESPACE" rollout status deployment/topology2-cpu-gate-epp --timeout=90s >/dev/null
kubectl --context "$CONTEXT" -n "$NAMESPACE" rollout status deployment/topology2-inference-sim --timeout=90s

START=$(date -u +%Y-%m-%dT%H:%M:%SZ)
kubectl --context "$CONTEXT" -n "$NAMESPACE" port-forward svc/topology2-cpu-gate-epp 18081:8081 19090:9090 >"$TEMP_DIR/port-forward.log" 2>&1 &
PF_PID=$!
for _ in {1..30}; do curl -fsS http://127.0.0.1:19090/metrics >/dev/null 2>&1 && break; sleep 1; done
curl -fsS http://127.0.0.1:19090/metrics >/dev/null

TOKEN=$(kubectl --context "$CONTEXT" -n ate-system get secret actor-id-jwt-pool -o jsonpath='{.data.pool}' | base64 -d | \
  (cd "$SUBSTRATE_ROOT" && GOCACHE="$TEMP_DIR/go-cache" go run ./hack/topology2-smoke-token \
    -atespace "$ATESPACE" -actor "$ACTOR" -uid "$ACTOR_UID"))

SPOOF_CODE=$(curl -sS -o "$TEMP_DIR/spoof.json" -w '%{http_code}' \
  -H 'x-llm-d-actor-name: attacker' -H 'x-llm-d-actor-uid: attacker' \
  -H 'Content-Type: application/json' http://127.0.0.1:18081/v1/chat/completions \
  -d '{"model":"topology2-sim","messages":[{"role":"user","content":"spoof"}],"stream":true,"max_tokens":4}')
[[ "$SPOOF_CODE" != "200" ]] || { echo "spoof-only identity was accepted" >&2; exit 1; }

VALID_CODE=$(curl -sS -o "$TEMP_DIR/tool.json" -w '%{http_code}' \
  -H "Authorization: Bearer $TOKEN" -H 'x-llm-d-actor-name: attacker' -H 'x-llm-d-actor-uid: attacker' \
  -H 'Content-Type: application/json' http://127.0.0.1:18081/v1/chat/completions \
  -d '{"model":"topology2-sim","messages":[{"role":"user","content":"Use the lookup tool."}],"tools":[{"type":"function","function":{"name":"lookup","description":"Look up a value","parameters":{"type":"object","properties":{"key":{"type":"string"}},"required":["key"]}}}],"stream":true,"max_tokens":32}')
[[ "$VALID_CODE" == "200" ]] && rg -q 'tool_calls' "$TEMP_DIR/tool.json" && rg -q '\[DONE\]' "$TEMP_DIR/tool.json"

kubectl --context "$CONTEXT" -n "$NAMESPACE" scale deployment topology2-inference-sim --replicas=0
kubectl --context "$CONTEXT" -n "$NAMESPACE" wait --for=delete pod -l app.kubernetes.io/name=topology2-inference-sim --timeout=60s
curl -sS --max-time 60 -o "$TEMP_DIR/recovery.json" -w '%{http_code}' \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  http://127.0.0.1:18081/v1/chat/completions \
  -d '{"model":"topology2-sim","messages":[{"role":"user","content":"Return after endpoint recovery."}],"stream":true,"max_tokens":16}' >"$TEMP_DIR/recovery.code" &
REQUEST_PID=$!
sleep 2
kubectl --context "$CONTEXT" -n "$NAMESPACE" scale deployment topology2-inference-sim --replicas=1
kubectl --context "$CONTEXT" -n "$NAMESPACE" rollout status deployment/topology2-inference-sim --timeout=90s
wait "$REQUEST_PID"
[[ "$(<"$TEMP_DIR/recovery.code")" == "200" ]] && rg -q '\[DONE\]' "$TEMP_DIR/recovery.json"

for pod in $(kubectl --context "$CONTEXT" -n ate-system get pods -l app=ate-api-server -o name); do
  kubectl --context "$CONTEXT" -n ate-system logs "$pod" -c ate-api-server --since-time="$START"
done | jq -c "select(.method==\"/substrate.ateapi.v1.Control/ApplyTopology2Signal\" and .req.actor_uid==\"$ACTOR_UID\")" >"$TEMP_DIR/signals.jsonl"

kubectl --context "$CONTEXT" -n "$NAMESPACE" logs deployment/topology2-cpu-gate-epp -c epp --since-time="$START" >"$TEMP_DIR/epp.log"
if rg -q '"severity_text":"ERROR".*(Failed to reconcile Agent Substrate actor|Failed to list Agent Substrate actors)' "$TEMP_DIR/epp.log"; then
  echo "agent-substrate reconciliation logged a control-plane error" >&2
  exit 1
fi

jq -e -s --arg principal "$PRINCIPAL" '
  all(.[]; .err == null and .principal.ID == $principal) and
  ([.[].req.kind] | contains(["session_waits","inference_pool_saturation","tool_call_started","turn_ended"])) and
  any(.[]; .req.kind == "tool_call_started" and any(.resp.decisions[]?; .action == "resume")) and
  any(.[]; .req.kind == "session_waits" and .req.wait_estimate_millis >= 250 and any(.resp.decisions[]?; .action == "suspend"))
' "$TEMP_DIR/signals.jsonl" >/dev/null

ACTOR_JSON=$(ate get actor "$ACTOR" -a "$ATESPACE" -o json 2>"$TEMP_DIR/kubectl-ate.err")
[[ "$(jq -r .status.state <<<"$ACTOR_JSON")" == "ACTOR_STATE_SUSPENDED" ]]

jq -n --arg at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" --arg principal "$PRINCIPAL" \
  --arg actor_state "ACTOR_STATE_SUSPENDED" --argjson gpu_count "$GPU_COUNT" \
  '{result:"pass",qualified_at:$at,gpu_allocatable:$gpu_count,mtls_principal:$principal,actor_state:$actor_state,identity_spoof_rejected:true,signals:["session_waits","inference_pool_saturation","tool_call_started","turn_ended"]}'

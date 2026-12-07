#!/usr/bin/env bash

set -o errexit -o nounset -o pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
POC_NAMESPACE="${POC_NAMESPACE:-llm-d-agentic-poc}"
POC_IMAGE_TAG="${POC_IMAGE_TAG:-localhost:5001/agentic-lifecycle-poc:dev}"
POC_TEMPLATE="${POC_TEMPLATE:-agentic-lifecycle-poc-v2}"
POC_ACTOR_PREFIX="${POC_ACTOR_PREFIX:-trial-agent}"
POC_ACTOR_COUNT="${POC_ACTOR_COUNT:-5}"
POC_WORKER_REPLICAS="${POC_WORKER_REPLICAS:-5}"
KUBECTL_CONTEXT="${KUBECTL_CONTEXT:-kind-llmd-agentic-poc}"
ATE_CLI="${ATE_CLI:-kubectl-ate}"

if [[ -z "${SUBSTRATE_WORKER_IMAGE:-}" ]]; then
  echo "SUBSTRATE_WORKER_IMAGE is required" >&2
  exit 2
fi

docker build --tag "${POC_IMAGE_TAG}" "${ROOT}"
docker push "${POC_IMAGE_TAG}"
POC_IMAGE="$(docker image inspect --format '{{index .RepoDigests 0}}' "${POC_IMAGE_TAG}")"
if [[ "${POC_IMAGE}" != *@sha256:* ]]; then
  echo "could not resolve a digest-pinned PoC image from ${POC_IMAGE_TAG}" >&2
  exit 2
fi

export POC_NAMESPACE POC_IMAGE POC_TEMPLATE POC_WORKER_REPLICAS SUBSTRATE_WORKER_IMAGE

envsubst < "${ROOT}/manifests/broker.yaml.tmpl" |
  kubectl --context "${KUBECTL_CONTEXT}" apply -f -
envsubst < "${ROOT}/manifests/workerpool.yaml.tmpl" |
  kubectl --context "${KUBECTL_CONTEXT}" apply -f -

kubectl --context "${KUBECTL_CONTEXT}" -n "${POC_NAMESPACE}" \
  rollout status deployment/mock-broker --timeout=180s

if ! "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" get atespace "${POC_NAMESPACE}" >/dev/null 2>&1; then
  "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" create atespace "${POC_NAMESPACE}"
fi

if ! "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" get actor-template "${POC_TEMPLATE}" -a "${POC_NAMESPACE}" >/dev/null 2>&1; then
  envsubst < "${ROOT}/manifests/actor-template.yaml.tmpl" |
    "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" create actor-template -f -
fi

for actor_number in $(seq 1 "${POC_ACTOR_COUNT}"); do
  actor_name="${POC_ACTOR_PREFIX}-${actor_number}"
  if ! "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" get actor "${actor_name}" -a "${POC_NAMESPACE}" >/dev/null 2>&1; then
    "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" create actor "${actor_name}" -a "${POC_NAMESPACE}" --template "${POC_TEMPLATE}"
  fi

  if ! "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" get egress-policy "${actor_name}" -a "${POC_NAMESPACE}" -o json 2>/dev/null |
    grep -q '"rules"'; then
    envsubst < "${ROOT}/manifests/egress-policy.yaml.tmpl" |
      "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" create egress-policy "${actor_name}" -a "${POC_NAMESPACE}" -f -
  fi
done

echo "PoC resources are ready in ${KUBECTL_CONTEXT}."
echo "Created ${POC_ACTOR_COUNT} actors named ${POC_ACTOR_PREFIX}-1..${POC_ACTOR_COUNT}."
echo "Run kubectl --context ${KUBECTL_CONTEXT} -n ${POC_NAMESPACE} port-forward service/mock-broker 8081:8080."

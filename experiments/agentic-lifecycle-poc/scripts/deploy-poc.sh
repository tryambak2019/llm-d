#!/usr/bin/env bash

set -o errexit -o nounset -o pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
POC_NAMESPACE="${POC_NAMESPACE:-llm-d-agentic-poc}"
POC_IMAGE_TAG="${POC_IMAGE_TAG:-localhost:5001/agentic-lifecycle-poc:dev}"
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

export POC_NAMESPACE POC_IMAGE SUBSTRATE_WORKER_IMAGE

envsubst < "${ROOT}/manifests/broker.yaml.tmpl" |
  kubectl --context "${KUBECTL_CONTEXT}" apply -f -
envsubst < "${ROOT}/manifests/workerpool.yaml.tmpl" |
  kubectl --context "${KUBECTL_CONTEXT}" apply -f -

kubectl --context "${KUBECTL_CONTEXT}" -n "${POC_NAMESPACE}" \
  rollout status deployment/mock-broker --timeout=180s

if ! "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" get atespace "${POC_NAMESPACE}" >/dev/null 2>&1; then
  "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" create atespace "${POC_NAMESPACE}"
fi

if ! "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" get actor-template agentic-lifecycle-poc -a "${POC_NAMESPACE}" >/dev/null 2>&1; then
  envsubst < "${ROOT}/manifests/actor-template.yaml.tmpl" |
    "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" create actor-template -f -
fi

if ! "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" get actor agent-1 -a "${POC_NAMESPACE}" >/dev/null 2>&1; then
  "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" create actor agent-1 -a "${POC_NAMESPACE}" --template agentic-lifecycle-poc
fi

if ! "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" get egress-policy agent-1 -a "${POC_NAMESPACE}" -o json 2>/dev/null |
  grep -q '"rules"'; then
  envsubst < "${ROOT}/manifests/egress-policy.yaml.tmpl" |
    "${ATE_CLI}" --context "${KUBECTL_CONTEXT}" create egress-policy agent-1 -a "${POC_NAMESPACE}" -f -
fi

echo "PoC resources are ready in ${KUBECTL_CONTEXT}."
echo "Run ${ATE_CLI} --context ${KUBECTL_CONTEXT} proxy actor agent-1 8000:8080 -a ${POC_NAMESPACE}."
echo "Run kubectl --context ${KUBECTL_CONTEXT} -n ${POC_NAMESPACE} port-forward service/mock-broker 8081:8080."

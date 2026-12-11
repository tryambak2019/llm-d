#!/usr/bin/env bash
# Resolve the independently cached GitHub-built actor image without rebuilding it.

set -euo pipefail

readonly repository="${GITHUB_REPOSITORY:-tryambak2019/llm-d}"
readonly branch='poc/llm-d-agentic-topology2'
readonly workflow='agentic-topology2-staged.yaml'
readonly image_repo="${TOPOLOGY2_ACTOR_IMAGE_REPO:-ghcr.io/tryambak2019/llm-d-agentic-topology2-actor}"

fail() { printf 'Error: %s\n' "$1" >&2; exit 1; }
for command in docker gh jq; do command -v "$command" >/dev/null || fail "$command is required"; done

run_json() {
  if [[ -n ${GITHUB_RUN_ID:-} ]]; then
    gh run view "$GITHUB_RUN_ID" --repo "$repository" --json databaseId,status,conclusion,headSha,url
  else
    gh run list --repo "$repository" --workflow "$workflow" --branch "$branch" \
      --limit 1 --json databaseId,status,conclusion,headSha,url | jq -e '.[0]'
  fi
}

resolve_image() {
  local run status conclusion sha manifest digest
  run=$(run_json)
  status=$(jq -r .status <<<"$run")
  conclusion=$(jq -r '.conclusion // ""' <<<"$run")
  [[ "$status" == completed && "$conclusion" == success ]] || {
    jq -r '"run=\(.databaseId) status=\(.status) conclusion=\(.conclusion // "-") url=\(.url)"' <<<"$run" >&2
    fail 'actor image is not ready; return later or set GITHUB_RUN_ID to a completed run'
  }
  sha=$(jq -r .headSha <<<"$run")
  manifest=$(docker buildx imagetools inspect "$image_repo:sha-$sha" --raw)
  digest=$(jq -r '
    if has("manifests") then
      [.manifests[]
       | select(.platform.os == "linux" and .platform.architecture == "amd64")
       | select((.annotations["vnd.docker.reference.type"] // "") != "attestation-manifest")
       | .digest][0] // empty
    else empty end
  ' <<<"$manifest")
  if [[ -z "$digest" ]]; then
    digest=$(docker buildx imagetools inspect "$image_repo:sha-$sha" \
      --format '{{json .Manifest.Digest}}' | tr -d '"')
  fi
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || fail 'could not resolve AMD64 image digest'
  printf '%s@%s\n' "$image_repo" "$digest"
}

case "${1:-}" in
  status)
    run_json | jq -r '"run=\(.databaseId) status=\(.status) conclusion=\(.conclusion // "-")\ncommit=\(.headSha)\nurl=\(.url)"'
    ;;
  resolve)
    resolve_image
    ;;
  *)
    printf 'Usage: %s {status|resolve}\n' "$0" >&2
    exit 2
    ;;
esac

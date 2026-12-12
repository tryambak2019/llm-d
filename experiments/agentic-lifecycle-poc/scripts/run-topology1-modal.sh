#!/usr/bin/env bash
# Reusable GitHub-image + Modal validation driver for the Topology 1 PoC.

set -euo pipefail

readonly root="$(cd "$(dirname "$0")/.." && pwd)"
readonly repository_root="$(git -C "$root" rev-parse --show-toplevel)"
readonly expected_branch='poc/llm-d-agentic-lifecycle'
readonly github_repo="${GITHUB_REPOSITORY:-tryambak2019/llm-d}"
readonly workflow_file='agentic-topology1-modal-image.yaml'
readonly image_repo="${LLMD_TOPOLOGY1_IMAGE_REPO:-ghcr.io/tryambak2019/llm-d-agentic-topology1}"
readonly modal_app="$root/modal_topology1.py"
readonly results_volume='llmd-agentic-topology1-results'

gpu=${MODAL_GPU:-L4}
poll_seconds=${GITHUB_POLL_SECONDS:-15}
modal=(uvx --from "modal==1.7.0" modal)

usage() {
  cat <<'EOF'
Usage:
  scripts/run-topology1-modal.sh status
  scripts/run-topology1-modal.sh wait-image
  scripts/run-topology1-modal.sh stage
  scripts/run-topology1-modal.sh deploy-endpoint
  scripts/run-topology1-modal.sh validate [GPU]
  scripts/run-topology1-modal.sh all [GPU]
  scripts/run-topology1-modal.sh get-results [LOCAL_DIRECTORY]

Commands:
  status       Show the latest matching GitHub image run without waiting.
  wait-image   Wait for that run and print its immutable Linux/AMD64 image ref.
  stage        Wait for the image, then cache the pinned model on CPU storage.
  deploy-endpoint  Deploy the private endpoint from the immutable image digest.
  validate     Run five requests through Envoy, the llm-d EPP, and vLLM.
  all          Wait, stage, validate on a GPU, then download the evidence.
  get-results  Download persistent evidence without allocating a GPU.

Environment overrides:
  LLMD_TOPOLOGY1_IMAGE       Immutable image@sha256 ref; skips GitHub wait.
  LLMD_TOPOLOGY1_IMAGE_REPO  GHCR repository used to resolve the image.
  GITHUB_REPOSITORY          GitHub owner/repository (default: tryambak2019/llm-d).
  GITHUB_RUN_ID              Exact Actions run instead of the latest branch run.
  GITHUB_TOKEN               Optional token for authenticated GitHub API requests.
  GITHUB_POLL_SECONDS        Poll interval (default: 15).
  MODAL_GPU                  Modal GPU type (default: L4).
  MODAL_RESULTS_DIR          Local evidence destination.

The model Volume and image layers are reused. GPU Functions scale to zero after
each validation; `stage` and `get-results` do not request a GPU. This validates
live llm-d routing but does not run the local Agent Substrate actor experiment.
EOF
}

fail() {
  printf 'Error: %s\n' "$1" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null || fail "$1 is required."
}

check_local_state() {
  [[ $(git -C "$repository_root" branch --show-current) == "$expected_branch" ]] || \
    fail "worktree is not on $expected_branch"
  [[ -f "$modal_app" ]] || fail "missing Modal app: $modal_app"
}

ensure_modal_auth() {
  "${modal[@]}" profile current >/dev/null
}

github_api() {
  local headers=(
    -H 'Accept: application/vnd.github+json'
    -H 'X-GitHub-Api-Version: 2022-11-28'
  )
  if [[ -n ${GITHUB_TOKEN:-} ]]; then
    headers+=(-H "Authorization: Bearer $GITHUB_TOKEN")
  fi
  curl -fsSL "${headers[@]}" "$1"
}

latest_run_json() {
  if [[ -n ${GITHUB_RUN_ID:-} ]]; then
    github_api "https://api.github.com/repos/$github_repo/actions/runs/$GITHUB_RUN_ID"
    return
  fi

  local encoded_branch runs_url
  encoded_branch=${expected_branch//\//%2F}
  runs_url="https://api.github.com/repos/$github_repo/actions/workflows"
  runs_url+="/$workflow_file/runs?branch=$encoded_branch&per_page=20"
  github_api "$runs_url" |
    jq -c --arg branch "$expected_branch" \
      '[.workflow_runs[] | select(.head_branch == $branch)][0] // empty'
}

print_run() {
  jq -r '
    "run=\(.id) status=\(.status) conclusion=\(.conclusion // "-")\n" +
    "commit=\(.head_sha)\nurl=\(.html_url)"
  '
}

wait_for_image_run() {
  local run run_id run_state conclusion
  run=$(latest_run_json)
  [[ -n "$run" ]] || fail 'no matching GitHub image workflow run found'
  run_id=$(jq -r '.id' <<<"$run")

  while true; do
    run=$(github_api "https://api.github.com/repos/$github_repo/actions/runs/$run_id")
    print_run <<<"$run" >&2
    run_state=$(jq -r '.status' <<<"$run")
    [[ "$run_state" == completed ]] && break
    sleep "$poll_seconds"
  done

  conclusion=$(jq -r '.conclusion' <<<"$run")
  [[ "$conclusion" == success ]] || \
    fail "GitHub image workflow $run_id concluded: $conclusion"
  printf '%s\n' "$run"
}

resolve_image() {
  if [[ -n ${LLMD_TOPOLOGY1_IMAGE:-} ]]; then
    [[ "$LLMD_TOPOLOGY1_IMAGE" == *@sha256:* ]] || \
      fail 'LLMD_TOPOLOGY1_IMAGE must use image@sha256:<digest>'
    printf '%s\n' "$LLMD_TOPOLOGY1_IMAGE"
    return
  fi

  local run head_sha tag manifest digest
  run=$(wait_for_image_run)
  head_sha=$(jq -r '.head_sha' <<<"$run")
  tag="$image_repo:sha-$head_sha"
  manifest=$(docker buildx imagetools inspect "$tag" --raw)
  digest=$(jq -r '
    if has("manifests") then
      [.manifests[]
        | select(.platform.os == "linux")
        | select(.platform.architecture == "amd64")
        | select((.annotations["vnd.docker.reference.type"] // "") != "attestation-manifest")
        | .digest][0] // empty
    else empty end
  ' <<<"$manifest")
  if [[ -z "$digest" ]]; then
    digest=$(docker buildx imagetools inspect "$tag" \
      --format '{{json .Manifest.Digest}}' | tr -d '"')
  fi
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || \
    fail "could not resolve a runnable AMD64 digest for $tag"
  printf '%s@%s\n' "$image_repo" "$digest"
}

stage_model() {
  local image_ref=$1
  printf 'Staging %s on CPU storage with %s\n' 'Qwen/Qwen3-1.7B' "$image_ref" >&2
  (cd "$repository_root" && LLMD_TOPOLOGY1_IMAGE="$image_ref" \
    "${modal[@]}" run "$modal_app::stage")
}

deploy_endpoint() {
  local image_ref=$1
  printf 'Deploying private endpoint from %s\n' "$image_ref" >&2
  (cd "$repository_root" && LLMD_TOPOLOGY1_IMAGE="$image_ref" \
    "${modal[@]}" deploy "$modal_app")
}

run_validation() {
  local image_ref=$1 requested_gpu=$2
  printf 'Running live llm-d routing validation on %s with %s\n' \
    "$requested_gpu" "$image_ref" >&2
  (cd "$repository_root" && LLMD_TOPOLOGY1_IMAGE="$image_ref" \
    "${modal[@]}" run "$modal_app::main" --gpu "$requested_gpu")
}

download_results() {
  local destination=$1
  mkdir -p "$destination"
  "${modal[@]}" volume get "$results_volume" / "$destination"
  printf 'Evidence downloaded to %s\n' "$destination"
}

require_command curl
require_command docker
require_command git
require_command jq
require_command uvx
check_local_state

mode=${1:-}
case "$mode" in
  status)
    [[ $# -eq 1 ]] || fail 'status takes no arguments'
    run=$(latest_run_json)
    [[ -n "$run" ]] || fail 'no matching GitHub image workflow run found'
    print_run <<<"$run"
    ;;
  wait-image)
    [[ $# -eq 1 ]] || fail 'wait-image takes no arguments'
    resolve_image
    ;;
  stage)
    [[ $# -eq 1 ]] || fail 'stage takes no arguments'
    ensure_modal_auth
    image_ref=$(resolve_image)
    stage_model "$image_ref"
    ;;
  deploy-endpoint)
    [[ $# -eq 1 ]] || fail 'deploy-endpoint takes no arguments'
    ensure_modal_auth
    image_ref=$(resolve_image)
    deploy_endpoint "$image_ref"
    ;;
  validate)
    [[ $# -le 2 ]] || fail 'validate accepts at most one GPU argument'
    ensure_modal_auth
    image_ref=$(resolve_image)
    run_validation "$image_ref" "${2:-$gpu}"
    ;;
  all)
    [[ $# -le 2 ]] || fail 'all accepts at most one GPU argument'
    ensure_modal_auth
    image_ref=$(resolve_image)
    stage_model "$image_ref"
    run_validation "$image_ref" "${2:-$gpu}"
    destination=${MODAL_RESULTS_DIR:-"$PWD/modal-topology1-results"}
    download_results "$destination"
    ;;
  get-results)
    [[ $# -le 2 ]] || fail 'get-results accepts at most one destination'
    ensure_modal_auth
    destination=${2:-${MODAL_RESULTS_DIR:-"$PWD/modal-topology1-results"}}
    download_results "$destination"
    ;;
  -h|--help|'')
    usage
    ;;
  *)
    usage >&2
    fail "unknown mode: $mode"
    ;;
esac

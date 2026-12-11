#!/usr/bin/env bash
# Explicit-only Modal controls. No command here is called by GitHub Actions.

set -euo pipefail

readonly root="$(cd "$(dirname "$0")/.." && pwd)"
readonly repository_root="$(git -C "$root" rev-parse --show-toplevel)"
readonly modal_app="$repository_root/experiments/agentic-lifecycle-poc/modal_topology1.py"
readonly proven_image='ghcr.io/tryambak2019/llm-d-agentic-topology1@sha256:8f845da2e36bb1d19fdad743afa6e0eb6dbdbf4f682141ed6c500a378124987c'
readonly runtime_image="${TOPOLOGY2_MODAL_IMAGE:-$proven_image}"
modal=(uvx --from modal modal)

[[ "$runtime_image" == *@sha256:* ]] || {
  printf 'Error: TOPOLOGY2_MODAL_IMAGE must be image@sha256:<digest>\n' >&2
  exit 2
}

case "${1:-}" in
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
  *)
    printf 'Usage: %s {stage|deploy}\n' "$0" >&2
    printf 'The default reuses the proven immutable Topology 1 runtime; set TOPOLOGY2_MODAL_IMAGE only for a new GitHub-built digest.\n' >&2
    exit 2
    ;;
esac

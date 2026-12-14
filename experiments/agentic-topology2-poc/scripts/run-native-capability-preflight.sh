#!/usr/bin/env bash

set -euo pipefail

readonly root="$(cd "$(dirname "$0")/.." && pwd)"
readonly vllm_source="${VLLM_SOURCE_ROOT:-}"
readonly output="${TOPOLOGY2_PREFLIGHT_REPORT:-$root/artifacts/native-capability-preflight.json}"

if [[ -z "$vllm_source" ]]; then
  printf 'Error: VLLM_SOURCE_ROOT must name a local vLLM source checkout\n' >&2
  exit 2
fi

cd "$root"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 -m poc.native_capability_preflight \
  --vllm-source "$vllm_source" \
  --output "$output"

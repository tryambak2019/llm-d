# Topology 2 session resume and maintainer handoff

Date: 2026-12-12 (America/Toronto)

## Stage B update

Local deterministic P0 mechanism closure now passes through five real Agent
Substrate actors. The implementation is signed commit
`5368213b8162598005e91701474f2e8be0ce6da4`; it has not been pushed. Agent
Substrate remains unchanged at
`5641b74d36bb902076da2c521f98816ee3237804`.

The committed-source run `substrate-causal-1797110419321079000` passed with:

- five complete typed call → validation → real actor → durable result →
  continuation turns;
- authoritative lifecycle and actor container-effect events;
- no actor wake before validation and all five actors finally suspended;
- actor 1: proxy-represented reply loss, two attempts, one operation, one
  effect, committed result replayed;
- actor 2: external-loop close/reopen after durable result and before
  continuation, followed by successful recovery with no second effect;
- actors 3–5: one attempt, one operation, and one effect each;
- malformed, wrong-tenant, and stale-epoch controls rejected with unchanged
  actor operation counters;
- 4.203039 aggregate actor-worker seconds and 6.446143 seconds of lifecycle
  overhead;
- zero final failures or telemetry errors.

The first Stage B attempt is invalid and excluded. It established that the
Substrate proxy reports the injected post-commit disconnect as HTTP 503 rather
than a raw socket error. The external loop now retries only gateway statuses
502, 503, and 504 with the same causal identity. Cleanup returned all actors to
suspended state after the invalid attempt and both passing runs.

Stage B confidence is **9/10** for local deterministic P0 mechanism closure.
The remaining point is withheld because the inference producer is scripted and
the restart matrix covers one external-loop boundary, not all actor and
orchestrator races.

Primary new files:

```text
experiments/agentic-topology2-poc/poc/substrate_causal_gate.py
experiments/agentic-topology2-poc/scripts/run-substrate-causal.sh
experiments/agentic-topology2-poc/RUN-RESULTS-20261212.md
```

The next local milestone is a native structured llm-d response driving this
same already-proven protocol. It must not replace the structured response with
free-form JSON parsing. Complete crash/race injection and session-directed KV
control remain separate later gates.

## Executive state

The missing deterministic causal edge is implemented and passing in the
existing llm-d feature worktree. A typed model-shaped tool call now causes a
validated actor dispatch, one durable effect, a durable tool result, and a
continuation inference request. The result is intentionally labelled as local
scripted-inference evidence, not live-LLM or real Agent Substrate lifecycle
evidence.

The implementation is committed locally as signed, DCO-compliant commit:

```text
7460a8f9899c804101e525579aa37117fcd54b69
Add causal Topology 2 protocol gate
```

The commit signature was verified as good. At the implementation checkpoint,
the branch was clean and ten commits ahead of its tracked remote. This handoff
is recorded in a subsequent signed commit and the complete branch is published
to its tracked origin branch.

## Repositories, branches, and pinned revisions

### llm-d experiment worktree

```text
Worktree: /Users/happyuser/Desktop/llm-d-agentic-topology2
Branch: poc/llm-d-agentic-topology2
Implementation commit: 7460a8f9899c804101e525579aa37117fcd54b69
Upstream: origin/poc/llm-d-agentic-topology2
Publication target: origin/poc/llm-d-agentic-topology2
Pinned local origin/main: 7921182b690e0fa97d79b14ebed1233118a9f5e0
```

The causal-gate commit is one of the ten implementation commits published in
the branch update. The other nine contain the previously developed
Modal/KV/lifecycle experiment work. Inspect the published series with:

```bash
git -C /Users/happyuser/Desktop/llm-d-agentic-topology2 \
  log --oneline --decorate origin/poc/llm-d-agentic-topology2 -n 12
```

### Agent Substrate

```text
Repository: /Users/happyuser/Desktop/substrate
Branch: main
HEAD: 5641b74d36bb902076da2c521f98816ee3237804
Local origin/main: 5641b74d36bb902076da2c521f98816ee3237804
```

No Agent Substrate source was changed. Current evidence does not justify an
Agent Substrate component patch: its existing APIs already provide durable,
addressable, suspendable session actors for this architecture.

### Associated standalone harness

```text
/Users/happyuser/Desktop/llm-d/.claude/scratchwork/llmd-asub/
  agentic-topology2-modal-harness
```

The standalone harness was synchronized through commit `7460a8f9`. Its
`COPY-NOTES.md` records that provenance. The copied causal gate was executed
independently and passed five sessions with no failures.

## What changed in commit 7460a8f9

The commit adds or changes only the experiment harness and its documentation:

- `poc/protocol.py`
  - immutable typed `ToolCall` and `InferenceResponse` objects;
  - strict `state_get` and `state_put` argument schemas;
  - no parsing of free-form model text as a tool call;
  - deterministic typed scripted producer for the GPU-free gate.
- `poc/external_loop.py`
  - serialized causal turn across inference, dispatch, result, and continuation;
  - durable history roles `user`, `assistant_tool_call`, `tool`, `assistant`;
  - correlated inference request, turn, and tool-call identifiers;
  - session epoch carried through mapping, dispatch, and events;
  - stale generation and stale epoch rejection before dispatch.
- `poc/tool_actor.py`
  - session epoch validation and inclusion in the durable idempotency identity;
  - migration of legacy five-field idempotency keys to the epoch-aware format;
  - replayed committed results remain one-effect results.
- `poc/causal_gate.py`
  - five isolated local actor services and five concurrent sessions;
  - deterministic after-commit reply loss on session 1;
  - malformed-output, wrong-tenant, and stale-epoch negative controls;
  - machine-readable JSON and event evidence.
- `tests/test_topology2.py`
  - direct causal-chain, malformed-output, and stale-epoch regression tests.
- `README.md`, `REPRODUCIBILITY.md`, and `RUN-RESULTS-20261212.md`
  - exact commands, source pins, result boundaries, confidence score, and PR
    decomposition.

## Verified result

### Full local test suite

```bash
cd /Users/happyuser/Desktop/llm-d-agentic-topology2/experiments/agentic-topology2-poc
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. \
  python3 -m unittest discover -s tests -v
```

Recorded result:

```text
53 tests passed
Elapsed: 9.294 seconds
```

The HTTP protocol tests bind temporary localhost ports. A restricted execution
sandbox may need localhost binding permission; a bind `PermissionError` is an
environmental restriction rather than an application assertion failure.

### Deterministic causal gate

```bash
cd /Users/happyuser/Desktop/llm-d-agentic-topology2/experiments/agentic-topology2-poc
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. \
  python3 -m poc.causal_gate \
  --output-dir artifacts/causal-gate-20261212-rerun
```

Recorded result:

```text
status: passed
sessions: 5
failures: []
elapsed: 0.041575 seconds
session 1: 2 attempts, 1 operation, 1 effect
sessions 2-5: 1 attempt, 1 operation, 1 effect each
malformed call rejected before dispatch: true
wrong tenant rejected: true
stale session epoch rejected: true
```

Each successful session contains the complete durable history sequence:

```text
user -> assistant_tool_call -> tool -> assistant
```

### Preserved standalone evidence

```text
/Users/happyuser/Desktop/llm-d/.claude/scratchwork/llmd-asub/
  agentic-topology2-modal-harness/experiments/agentic-topology2-poc/
  artifacts/causal-gate-20261212/causal-gate.json

/Users/happyuser/Desktop/llm-d/.claude/scratchwork/llmd-asub/
  agentic-topology2-modal-harness/experiments/agentic-topology2-poc/
  artifacts/causal-gate-20261212/events.jsonl
```

The worktree artifact directory is ignored by Git. Stable assertions and the
exact execution record are committed in `RUN-RESULTS-20261212.md`; the raw
run-specific UUIDs and timestamps are retained in the standalone harness.

## Bounded claim and confidence

Supported claim:

> The Topology 2 external harness can transform one typed model-shaped tool
> call into one validated durable actor effect and feed the durable result into
> a continuation request, preserving the one-effect result across deterministic
> reply loss.

Confidence: **9/10** for this bounded deterministic claim.

Reasons for the score:

- every causal edge has correlated identifiers;
- durable history and actor state are inspected;
- reply loss exercises the ambiguous commit boundary;
- the retry produces two attempts but one effect;
- malformed output is proven not to reach an actor;
- tenant, generation, and epoch identities are enforced;
- the result passes in both the feature worktree and copied standalone harness.

One point is withheld because the inference producer and HTTP actor services in
this gate are local deterministic test components. This gate alone does not
prove live native tool calling or real Agent Substrate lifecycle behavior on
the same causal path.

## Existing-main capabilities versus required changes

### Works with the pinned llm-d and Agent Substrate mains

- llm-d supplies the external inference route used by the recorded live trials.
- Agent Substrate supplies actor creation, addressing, durable storage,
  suspension, resumption, and deletion.
- The external-loop architecture can keep history, model credentials, and pure
  Q&A outside actors.
- The existing live lifecycle evidence demonstrates selective actor wake-up
  with pinned Qwen3-1.7B inference.

Relevant existing evidence:

```text
.../artifacts/modal-live-20261211-192834/comparison.json
.../artifacts/modal-performance-20261211-205223/comparison.json
```

The first comparison contains valid five-actor selective and always-on trials;
the selective arm records approximately 1.995 actor-worker seconds versus
approximately 15.894 for always-on. The performance comparison contains twenty
valid trials, ten repetitions per arm.

### Harness behavior added by this branch

- interpreting a typed inference response as a validated tool call;
- owning session history and the session-to-actor mapping;
- generating and propagating causal identifiers;
- idempotent dispatch and durable replay;
- feeding the tool result into continuation inference;
- deterministic negative controls and result classification.

This behavior is an external orchestration placement, not proof of an upstream
defect in either repository.

### Claims that require more integration or component capability

1. **Live native model tool-call causality**
   - The deployed experiment route is `/v1/completions` and returns text.
   - The pinned runtime has not demonstrated a native typed tool-call response.
   - Required work: confirm a supported llm-d/vLLM chat/tool-call API and model
     template, then adapt that typed response into the existing protocol.

2. **Real suspended actor on the causal path**
   - The causal gate uses local actors.
   - The existing Substrate experiment runs real actors but scripts tool calls
     independently of model output.
   - Required work: feed the validated causal call through the existing real
     Substrate mapping and rerun lifecycle assertions.

3. **External-loop crash recovery**
   - Actor result and effect are durable.
   - A crash between actor commit and continuation is not exercised.
   - Required work: durable turn journal plus restart tests at each boundary.

4. **Production identity and authorization**
   - Tenant identity is asserted and checked by the harness.
   - It is not derived from a production identity plane.
   - Required work: an authenticated ownership and actor-addressing design.

5. **Session-directed KV lifecycle**
   - Existing KV offload is automatic and content-addressed.
   - It is not explicit per-session demotion/promotion.
   - Required work belongs in llm-d/vLLM routing or connector capability and
     must remain separate from tool-call correctness.

6. **Production reliability and capacity**
   - Five deterministic sessions and bounded Modal studies do not establish
     p95/p99 reliability or fleet sizing.
   - Required work: admission-controlled trials across independent lifecycles,
     failures, models, context sizes, and pressure distributions.

## Maintainer-facing PR strategy

The strongest review strategy is evidence-first and decomposed by ownership.

### PR 1: deterministic external causal gate

Use commit `7460a8f9` as the focused harness change. Its claim is limited to the
typed orchestration and one-effect durability invariant. Include the exact
source pins, commands, result table, non-claims, and the local/standalone pass.

Do not describe this PR as native llm-d tool calling, a production agent
runtime, or complete Topology 2 closure.

### PR 2: live structured-tool integration

Create this only after the supported inference API and model template are
confirmed. The acceptance condition should be the same causal identifiers and
history chain, with a real typed model response replacing the scripted
producer. This isolates model/API variability from the already proven protocol.

### PR 3: real Agent Substrate causal lifecycle

Feed PR 2's validated call through the existing Substrate mapping. Request a
Substrate component change only if this run demonstrates a missing lifecycle,
identity, addressing, or durable-storage primitive. Current evidence does not
justify such a change.

### Separate proposal: session-directed KV placement

Keep KV policy independent. It changes cache placement and performance, not
tool-call correctness. Use the fixed two-lifecycle 24 GiB CPU-tier contract and
its cost caps for that proposal; do not use a KV pass as proof of end-to-end
Topology 2 correctness.

This decomposition makes each PR falsifiable, narrows reviewer scope, and
prevents successful results in one layer from being used as evidence for an
untested adjacent layer.

## Recommended next execution order

1. Review the published feature-branch series and its aggregate diff against
   the intended PR base.
2. Open the deterministic harness PR with the bounded claim and linked
   reproduction documents.
3. Confirm supported structured tool calling on the pinned llm-d/vLLM/model
   configuration without changing the causal protocol.
4. Add a live inference adapter and prove the same typed causal chain.
5. Route that live causal call through real Agent Substrate actors and repeat
   the authoritative lifecycle comparison.
6. Add external-loop crash/restart injection before making reliability claims.
7. Pursue session-directed KV placement as a separate capability proposal.

## Safety, cost, and publication state

- No GPU, Modal app, Kubernetes cluster, or live Agent Substrate deployment was
  started for the causal-gate work.
- No credentials or model response text were written into the causal evidence.
- The standalone evidence contains run UUIDs and timestamps but no secrets.
- The feature branch is published to
  `origin/poc/llm-d-agentic-topology2` after explicit authorization.
- No PR, issue, or external message was created.

For any future Modal execution, retain the agreed bounds:

```text
600 GPU-seconds per lifecycle
1,200 GPU-seconds aggregate
$0.135 L4 per lifecycle
$0.27 aggregate L4
$0.40 aggregate Modal cost
Two valid lifecycles maximum
Failed infrastructure attempts require an explicit rerun decision
```

## Primary files to read first

In the feature worktree:

```text
experiments/agentic-topology2-poc/REPRODUCIBILITY.md
experiments/agentic-topology2-poc/RUN-RESULTS-20261212.md
experiments/agentic-topology2-poc/README.md
experiments/agentic-topology2-poc/poc/protocol.py
experiments/agentic-topology2-poc/poc/external_loop.py
experiments/agentic-topology2-poc/poc/causal_gate.py
experiments/agentic-topology2-poc/poc/tool_actor.py
experiments/agentic-topology2-poc/tests/test_topology2.py
```

Supporting analysis in this scratch directory:

```text
TOPOLOGY2-P0-PROTOCOL-CONTRACT-20261212.md
TOPOLOGY2-IMPLEMENTATION-GAP-MAP-20261212.md
TOPOLOGY2-END-TO-END-BASELINE-CONTRACT-20261212.md
TOPOLOGY2-P0-EXECUTION-PLAN-20261212.md
TOPOLOGY2-DOC-CLOSURE-REVIEW-20261212.md
TOPOLOGY2-KV-OFFLINE-CAPACITY-ANALYSIS.md
TOPOLOGY2-KV-RETENTION-BOUNDARY-RESULTS.md
TOPOLOGY2-SESSION-RESUME-20261211.md
```

## Resume command block

```bash
cd /Users/happyuser/Desktop/llm-d-agentic-topology2
git status --short --branch
git log --oneline --decorate -n 12
git verify-commit 7460a8f9899c804101e525579aa37117fcd54b69

cd experiments/agentic-topology2-poc
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. \
  python3 -m unittest discover -s tests -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. \
  python3 -m poc.causal_gate --output-dir artifacts/causal-gate-resume
```

Expected terminal state before the next local milestone:

```text
branch: poc/llm-d-agentic-topology2
HEAD: contains signed Stage B implementation commit 5368213b8162598005e91701474f2e8be0ce6da4
worktree: clean
remote divergence: inspect locally; Stage B changes were not pushed
tests: 55 passed
local causal gate: passed, 5 sessions, no failures
real Substrate causal gate: passed, 5 actors, no failures
```

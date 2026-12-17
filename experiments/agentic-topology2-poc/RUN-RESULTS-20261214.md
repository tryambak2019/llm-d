# Topology 2 existing-precedent composition results

Date: 2026-12-14 (America/Toronto)

This zero-GPU phase tests the revised first-principles decision: compose the
identity, lifecycle, admission, affinity, and KV mechanisms already present on
the three main branches before introducing a new signal transport or directed
KV API.

## Assumptions

- The next validation is single-cluster and may use one EPP replica. Multi-EPP
  ledger durability is a production gate, not a prerequisite for this PoC.
- Agent Substrate `actorUID`, scoped by trusted issuer and atespace, identifies
  an actor incarnation. A conversation ID is a separate leaf because one actor
  may own multiple model sessions.
- Lifecycle events are advisory reconciliation triggers. Agent Substrate
  read/list state remains authoritative because its event documentation warns
  that one dropped record can leave a consumer silently stale.
- Native automatic KV offload plus session affinity is the default mechanism.
  Directed demote, prefetch, or physical release requires measured evidence
  that the default cannot satisfy an explicit requirement.
- This repository contains the integration experiment and llm-d deployment
  material, not the llm-d-router implementation. The router accounting API in
  this change is therefore an explicit seam, not a claimed production patch.

## Grounded source snapshot

| Repository | Upstream main revision inspected | Reused precedent |
| --- | --- | --- |
| llm-d | `3ad35e52` | `agent-identity`, session affinity, Thunder Agent, native CPU KV offload |
| llm-d-async | `e9dff7d` | At-least-once delivery, generation identity, fencing, additive compatibility |
| Agent Substrate | `a5e8a37ba` | Actor JWT/OIDC/JWKS contract, lifecycle events, authoritative actor state |

## Implemented boundary

`poc.identity` now:

- verifies Agent Substrate ES256 and RS256 signatures from an injected JWKS
  cache;
- validates issuer, audience, `exp`, `nbf`, `iat`, actor token kind, subject,
  actor claims, and token ID;
- rejects `worker-for-actor` tokens;
- enforces optional `cnf.x5t#S256` certificate binding; and
- derives a non-reversible actor root and independent conversation leaf for the
  existing llm-d session-identity path.

The JWKS callback deliberately leaves OIDC discovery, TLS, caching, and
unknown-key refresh rate limiting at the ingress boundary, where an existing
OIDC implementation can own them.

`poc.lifecycle_adapter` now:

- consumes the existing `ate.actor.state_changed` and `ate.actor.crashed`
  vocabulary;
- treats every event as a trigger to read authoritative actor state;
- maps authoritative states to router accounting states `active`, `idle`, and
  `released` without moving KV bytes;
- makes duplicate and reordered event handling idempotent;
- repairs missed events through periodic enumeration; and
- releases an old session when its actor is deleted or recreated with a new
  UID.

## Zero-GPU results

| Property | Result |
| --- | --- |
| Valid ES256 actor token | Passed |
| Valid RS256 actor token | Passed |
| Modified signed payload | Rejected |
| Wrong audience | Rejected |
| Worker-for-actor token | Rejected |
| Expired token | Rejected |
| Non-base64url token | Rejected |
| Unknown `kid` refresh | Passed with one forced refresh |
| Certificate-bound token without/mismatched mTLS identity | Rejected |
| Stable actor root with independent conversation leaves | Passed |
| Existing Substrate crash-event parsing | Passed |
| Duplicate and reordered lifecycle events | Passed idempotently |
| Lost lifecycle event | Repaired by authoritative reconciliation |
| Actor deletion | Released router accounting |
| Same actor name recreated under a new UID | Old session released |
| Complete experiment suite | 133 tests passed |

No GPU, inference endpoint, Kubernetes mutation, or external signal broker was
used by this phase.

## Composition decisions

| Candidate | Decision | Basis and remaining boundary |
| --- | --- | --- |
| Agent Substrate actor JWT | Reuse with ingress binding | Correct issuer of actor identity; ingress binding and the documented stale-UID cache window remain. |
| Existing Substrate lifecycle events + reconciliation | Reuse with reconciliation | Correct vocabulary and authority ownership; events are lossy, so authoritative read/list repair is mandatory. |
| llm-d agent identity and session affinity | Reuse after authentication | Already routes session reuse; current examples still trust a caller header. |
| Thunder Agent admission ledger | Extend | Already owns saturation and working-set admission; explicit release and multi-EPP durability remain. |
| Native automatic CPU KV offload | Retain as feasibility evidence | Every bounded tested prefix was retained; real session-directed control remains unvalidated. |
| llm-d-async delivery semantics | Reuse semantics only | Deduplication and fencing are relevant; the complete async processor is not a low-latency lifecycle bus. |
| New universal cross-plane transport | Defer | A second state system is not justified before event-plus-reconciliation fails a stated requirement. |

## Remaining integration gates

1. Deploy the verifier at the llm-d ingress and inject only its derived key
   into the existing `agent-identity` path.
2. Implement the three idempotent router-accounting operations against the
   existing session ledger: mark active, mark idle, and release.
3. Connect the adapter to authoritative Agent Substrate read/list operations.
4. Run the one-EPP local kind integration using Thunder Agent, affinity, and
   native CPU offload.
5. Run a bounded GPU A/B only after that gate, measuring actor-worker time,
   TTFT, offload store/load bytes, held-session time, and deletion cleanup.

The revised coverage plot is
[`evidence/review-plots/protocol-contract-coverage.svg`](evidence/review-plots/protocol-contract-coverage.svg).

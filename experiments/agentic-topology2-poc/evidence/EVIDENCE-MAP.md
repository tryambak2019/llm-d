# Topology 2 evidence map

This map distinguishes verified mechanisms from remaining integration work.
It includes the native live bounded result produced from signed harness commit
`cbcead59fe712d1165acf1b5df79a1977cffffd6` and the schema-2 KV evidence.

| Capability | Status | Evidence | Remaining boundary |
| --- | --- | --- | --- |
| External history ownership | Verified in one live bounded lifecycle | Five live native turns record user → tool call → tool result → final assistant history | Repeated reliability evidence remains absent |
| Authenticated actor identity | Verified at the zero-GPU trust boundary | ES256 and RS256 signatures, issuer, audience, time, actor kind, subject/claim agreement, unknown-key refresh, and optional certificate binding | The verifier is not yet deployed at llm-d ingress |
| Actor-scoped model session key | Verified at the zero-GPU trust boundary | Authenticated issuer + atespace + actor UID root with independent hashed conversation leaves | Existing `agent-identity` still needs the derived-key injection |
| Durable session-to-actor mapping | Verified in harness | Actor UID, generation, session epoch, durable turn journal, and restart recovery | Production mapping must consume the authenticated key |
| Wrong-tenant and stale-epoch rejection | Verified | Local and real-Substrate gates reject controls without actor effects | Ingress integration remains absent |
| Durable transactional actor effect | Verified | Exactly one state effect under duplicate delivery and lost reply | Claim is limited to the tested state tools |
| Real Agent Substrate lifecycle | Verified | Five real actors, authoritative lifecycle windows, cleanup to suspended | Events must be wired to the adapter |
| Lifecycle loss/reorder repair | Verified in zero-GPU adapter tests | Duplicate and reordered events are idempotent; a missed event repairs from authoritative read/list; recreated UID releases the old session | Real Control API adapter and restart persistence remain |
| Native Responses tool-call consumption | Verified live and with fixture | The pinned live model produced five validated structured calls and five result continuations through real actors | Limited to one bounded lifecycle and two state tools |
| Continuation recovery | Verified live and with fixture | Persisted provider response identity survives the injected restart boundary | Additional crash/race boundaries remain |
| Live llm-d inference | Verified | Pinned Qwen3-1.7B native Responses route selected strict state tools | No production reliability or capacity claim |
| Automatic 24 GiB CPU KV retention | Verified | Two independent schema-2 lifecycles passed in forward/reverse order | Not session-directed placement or production sizing |
| Explicit session-directed KV control | Deferred pending evidence | No session-addressable demote/prefetch/release primitive was exercised | Propose only if automatic offload plus affinity fails a declared SLO |
| Router accounting release | Missing component hook | Adapter contract and idempotent model are tested | Thunder Agent has no explicit end-of-session signal |
| Multi-EPP ledger durability | Missing component hook | Single-EPP behavior is documented and sufficient for the next local gate | Thunder Agent ledger is currently in-process |
| Complete fault matrix | Partial | Duplicate delivery, reply loss, continuation restart, crash parsing, event duplicate/reorder, missed event, deletion, and actor recreation are covered | Concurrent recovery and multi-EPP failover remain |
| Production reliability | Not claimed | Mechanism and bounded capacity evidence only | Requires admission-controlled repeated end-to-end study |

## Permanent evidence

- `kv-tier-schema2/`: sanitized two-lifecycle KV retention reports, aggregate,
  raw hashes, and redaction contract.
- `native-live-bounded/`: sanitized live model → five real actors → native
  continuation report, complete raw-artifact hashes, and redaction contract.
- `../RUN-RESULTS-20261212.md`: maintainer-facing results and interpretation.
- CI artifact `topology2-protocol-gate-<commit>`: deterministic protocol gate;
  this is a temporary convenience copy, not the permanent record.

The full raw Modal logs, provider exports, one-second time series, and exact
operational identities remain local and ignored. Their SHA-256 hashes bind the
published reports to those retained originals.

## Closed live mechanism edge

```text
live pinned-model native Responses call
  -> strict validation
  -> current actor mapping
  -> one real actor effect
  -> function_call_output continuation
  -> final model response
```

The deterministic, synthetic native-protocol, and one bounded live form of this
edge are closed. The result does not establish production identity, complete
fault coverage, repeated reliability, capacity, or latency percentiles.

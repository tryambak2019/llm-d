# Topology 2 evidence map

This map distinguishes verified mechanisms from remaining integration work.
It includes the native live bounded result produced from signed harness commit
`cbcead59fe712d1165acf1b5df79a1977cffffd6` and the schema-2 KV evidence.

| Capability | Status | Evidence | Remaining boundary |
| --- | --- | --- | --- |
| External history ownership | Verified in one live bounded lifecycle | Five live native turns record user → tool call → tool result → final assistant history | Production identity and repeated reliability evidence remain absent |
| Durable session-to-actor mapping | Verified in harness | Actor UID, generation, session epoch, durable turn journal, and restart recovery | Mapping issuer is not production-authenticated |
| Wrong-tenant and stale-epoch rejection | Verified | Local and real-Substrate gates reject controls without actor effects | Production identity derivation remains absent |
| Durable transactional actor effect | Verified | Exactly one state effect under duplicate delivery and lost reply | Claim is limited to the tested state tools |
| Real Agent Substrate lifecycle | Verified | Five real actors, authoritative lifecycle windows, cleanup to suspended | No versioned cross-plane lifecycle event API |
| Native Responses tool-call consumption | Verified live and with fixture | The pinned live model produced five validated structured calls and five result continuations through real actors | Limited to one bounded lifecycle and two state tools |
| Continuation recovery | Verified live and with fixture | Persisted provider response identity survives the injected restart boundary | Additional crash/race boundaries remain |
| Live llm-d inference | Verified | Pinned Qwen3-1.7B native Responses route selected strict state tools | No production reliability or capacity claim |
| Automatic 24 GiB CPU KV retention | Verified | Two independent schema-2 lifecycles passed in forward/reverse order | Not session-directed placement or production sizing |
| Explicit session-directed KV control | Blocked | No session-addressable demote/prefetch/release primitive was exercised | Requires a separate router/connector proposal |
| Production identity | Partial | Tenant/session/request correlation is validated by the harness | Must derive from an authenticated production identity plane |
| Complete fault matrix | Partial | Duplicate delivery, reply loss, and one continuation restart are covered | Actor crash, reorder, concurrent recovery, broker loss, and partial deletion remain |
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

## Validated live mechanism edge

```text
live pinned-model native Responses call
  -> strict validation
  -> current actor mapping
  -> one real actor effect
  -> function_call_output continuation
  -> final model response
```

The deterministic, synthetic native-protocol, and one bounded live form of this
edge are validated. The result does not establish production identity, complete
fault coverage, repeated reliability, capacity, or latency percentiles.

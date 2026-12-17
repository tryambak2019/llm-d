# Topology 2 evidence map

This map distinguishes bounded evidence from remaining integration work. It
includes the earlier native live result, the schema-2 KV evidence, the deployed
zero-GPU gate, and the single integrated GPU lifecycle reported in
[`RUN-RESULTS-20261216.md`](../RUN-RESULTS-20261216.md).

| Capability | Status | Evidence | Remaining boundary |
| --- | --- | --- | --- |
| Router-to-Substrate transport | Verified once in the integrated lifecycle | Real router observations traversed mutually authenticated transport to the real Substrate API | Repeated-duration and multi-EPP behavior remain untested |
| Router signals 1–4 | Verified once with limitation | Seven records covered wait, saturation, tool-start, and turn-end | Control-plane records do not carry the workload correlation digest |
| Substrate policy to actor control | Verified once | One measured wait suspended the dedicated actor and tool start resumed it without control errors | Integrated validation used one actor and one EPP |
| Router workload identity and mTLS | Verified for the bounded path | Every selected signal used the expected SPIFFE principal; spoof-only identity was rejected by the pre-GPU gate | This does not establish a production tenant/session identity root |
| End-to-end signal correlation | Not validated | The workload digest is continuous through the inference bridge | Signal association relies on actor UID and the bounded capture window |
| Integrated raw-evidence availability | Unavailable | The original qualification path and expected files are documented in `RUN-RESULTS-20261216.md` | As of 2026-12-17, no local or archived copy has been verified; restore the bundle before independent raw recalculation |
| External history ownership | Verified in one live bounded lifecycle | Five live native turns record user → tool call → tool result → final assistant history | Production identity and repeated reliability evidence remain absent |
| Durable session-to-actor mapping | Verified in harness | Actor UID, generation, session epoch, durable turn journal, and restart recovery | Mapping issuer is not production-authenticated |
| Wrong-tenant and stale-epoch rejection | Verified | Local and real-Substrate gates reject controls without actor effects | Production identity derivation remains absent |
| Durable transactional actor effect | Verified | Exactly one state effect under duplicate delivery and lost reply | Claim is limited to the tested state tools |
| Real Agent Substrate lifecycle | Verified | Five real actors, authoritative lifecycle windows, cleanup to suspended | No integrated reverse-direction lifecycle event API |
| Native Responses tool-call consumption | Verified live and with fixture | The pinned live model produced five validated structured calls and five result continuations through real actors | Limited to one bounded lifecycle and two state tools |
| Continuation recovery | Verified live and with fixture | Persisted provider response identity survives the injected restart boundary | Additional crash/race boundaries remain |
| Live llm-d inference | Verified | Pinned Qwen3-1.7B native Responses route selected strict state tools | No production reliability or capacity claim |
| Automatic 24 GiB CPU KV retention | Verified | Two independent schema-2 lifecycles passed in forward/reverse order | Not session-directed placement or production sizing |
| Real session-directed KV control | Not exercised | A deterministic protocol model exercised demote/prefetch/release operations, and separate runs established retention/prefetch feasibility | No real session-addressed controller path ran end to end |
| Production tenant/session identity | Partial | Harness correlation and bounded router workload identity were validated separately | The mapping issuer must derive from an authenticated production identity plane |
| Complete fault matrix | Partial | Duplicate delivery, reply loss, and one continuation restart are covered | Actor crash, reorder, concurrent recovery, broker loss, and partial deletion remain |
| Production reliability | Not claimed | Mechanism and bounded capacity evidence only | Requires admission-controlled repeated end-to-end study |

## Permanent evidence

- `kv-tier-schema2/`: sanitized two-lifecycle KV retention reports, aggregate,
  raw hashes, and redaction contract.
- `native-live-bounded/`: sanitized live model → five real actors → native
  continuation report, complete raw-artifact hashes, and redaction contract.
- `../RUN-RESULTS-20261216.md`: integrated single-actor GPU measurements,
  interpretation, and the external raw-bundle map.
- `../RUN-RESULTS-20261212.md`: maintainer-facing results and interpretation.
- CI artifact `topology2-protocol-gate-<commit>`: deterministic protocol gate;
  this is a temporary convenience copy, not the permanent record.

The earlier native-live and KV reports are SHA-256-bound to raw artifacts. The
integrated GPU raw bundle was intentionally excluded from Git. As of
2026-12-17, no local or archived copy has been verified at the original path or
elsewhere in the accessible filesystem. Independent raw recalculation is
blocked until that bundle is restored. `RUN-RESULTS-20261216.md` records its
expected path and contents.

Historical machine reports retain experiment-era numeric confidence fields for
auditability. Objective acceptance uses their individual checks and status
fields; the numeric confidence values are not acceptance criteria.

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
edge are validated. The integrated Router-to-Substrate actor-control path was
demonstrated once with one actor. These results do not establish production
identity, complete fault coverage, repeated reliability, capacity, latency
percentiles, end-to-end signal correlation, or real session-directed KV
control.

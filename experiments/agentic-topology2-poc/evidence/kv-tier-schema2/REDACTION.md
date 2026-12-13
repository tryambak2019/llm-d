# Evidence redaction contract

The exporter uses a positive field allowlist. It never copies arbitrary raw
objects and then attempts to remove secrets afterward.

## Removed

- Modal App, Function, task, container, Volume, and internal image IDs;
- authenticated endpoint host, URL, workspace/account routing name;
- physical GPU UUID and cgroup identity;
- completion/provider correlation IDs;
- process IDs, temporary run directories, and absolute local paths;
- exact wall-clock timestamps and raw provider calls;
- logs, prompt text, response text, environment values, and credentials.

## Retained

- full Git source revisions;
- public immutable OCI digest, model revision, and runtime versions;
- GPU type, CPU-KV bytes, and enforced memory bytes;
- request/token counts, replay order, exact connector deltas, and timing;
- validity/outcome checks, diagnostic memory values, and bounded costs;
- SHA-256 hashes of raw reports and one-way hashes of lifecycle identities.

Identity hashes preserve proof that Apps, Functions, and tasks differed across
the two lifecycles without publishing the provider identifiers. They are
correlation evidence, not credentials or an authentication mechanism.

The verifier rejects forbidden keys and strings, requires every lifecycle and
aggregate check to pass, checks independent identity hashes, reconciles GPU
seconds, and validates every published-file hash.

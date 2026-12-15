# Native live evidence redaction

The publisher uses a positive field allowlist. The committed report excludes:

- credentials, request headers, and proxy-token material;
- Modal App, Function, task, endpoint, account, and container identifiers;
- actor UIDs, tool-call IDs, response IDs, and exact wall-clock correlation;
- absolute paths, raw logs, prompts, responses, databases, and event streams.

One-way SHA-256 hashes in `RAW-SHA256SUMS` bind the committed report to every
locally retained raw artifact. Raw evidence stays ignored and local.

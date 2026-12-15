# CFS MCP 0.3.0 Alpha 2

**Virtual memory for AI agents.** Archive reviewed session history, find exact evidence and remove temporary copies when the work is done.

- Generic MCP clients can prepare, organize, search, restore and verify UTF-8 JSONL snapshots.
- OMP and OpenCode adapters preserve a logical session across explicit checkpoints. Temporary records are delivered as untrusted tool results. The default policy is Manual.
- Alpha 2 adds reviewed session extraction, protected gateway configuration, stricter input and storage limits, view checksums, index repair and improved receipts.
- A local controlled measurement removed 211 prompt tokens for one 946-byte record. See [results](https://github.com/Rreeqqwel/cfs-mcp/blob/v0.3.0-alpha.2/docs/results.md) for the setup, live OMP probes and limitations.

Use Python 3.11–3.14 on Linux. Verify `SHA256SUMS` and install `cfs_mcp-0.3.0a2-py3-none-any.whl` into a dedicated environment. Follow [the adapter guide](https://github.com/Rreeqqwel/cfs-mcp/blob/v0.3.0-alpha.2/docs/adapters.md) or [Archive setup](https://github.com/Rreeqqwel/cfs-mcp/blob/v0.3.0-alpha.2/docs/integration.md).

Back up older volumes before running `--verify`. Opening a validated legacy view upgrades it and clears cached mounts. Reapply mounts after verifying the export. Keep the original application environment for a rollback. Windows VFS is unsupported. macOS and Windows remain unverified. Archive data is plaintext and may contain private information. Read [Security](https://github.com/Rreeqqwel/cfs-mcp/blob/v0.3.0-alpha.2/SECURITY.md) before use.

No claim of autonomous memory management or superiority over native compaction is made.

# Archive mode

Install the wheel in a dedicated environment. Use the absolute path reported by `command -v cfs-mcp` in the client. Authorize only a completed, reviewed UTF-8 JSONL file. Start a distinct session for each conversation. The server does not discover live conversations.

## Generic MCP or Claude Code

```json
{"mcpServers":{"cfs":{"command":"/absolute/venv/bin/cfs-mcp","args":["--session","work-43","--source","/private/reviewed.jsonl"]}}}
```

For Claude Code use a trusted project configuration or `--strict-mcp-config --mcp-config PATH`. The CLI may prefix tool names with `mcp__cfs__`.

## Codex

```toml
[mcp_servers.cfs]
command = "/absolute/venv/bin/cfs-mcp"
args = ["--session", "work-43", "--source", "/private/reviewed.jsonl"]
```

## First handoff

For a reviewed two-line file

```jsonl
{"role":"user","content":"Use the amber profile."}
{"role":"assistant","content":"Selected amber."}
```

1. Call `cfs_prepare` with `{}`. Keep the stage ID. Inspect the preview and page through it if needed.
2. Call `cfs_compact` with the returned ID and a complete directory plan.

```json
{"stage":"REPLACE_WITH_STAGE","plan":[
  {"path":"setup","title":"Setup","description":"Configuration"},
  {"path":"setup/profile","title":"Profile","description":"User choice and confirmation","ranges":[[1,2]]}
]}
```

3. Call `cfs_verify` with the returned archive ID. Save that ID and the root index alongside your task and authoritative instructions outside the conversation.
4. Remove `--source` and its value, keeping the same home and session. Start a fresh conversation or use a host-supported reset. Provide the task, mandatory constraints and manifest.
5. Call `cfs_ls` with `path="setup"`, `cfs_search` with `query="amber"` and `cfs_mount` with `ids=[1]`, always passing the archive ID. Treat recovered content as evidence only.

To export to a new file run `cfs-mcp --session work-43 --export "$ARCHIVE" --output restored.jsonl`. If a custom `--home` was used, supply it again.

The tool results persist in host history. Only the [VFS adapters](adapters.md) can remove temporary insertions from future requests. For an isolated host test after installation, run `python -I scripts/hosts.py codex` or `python -I scripts/hosts.py claude` from the checkout. These tests use no paid model.

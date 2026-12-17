# CFS MCP — Virtual memory for AI agents.

[![Cfs MCP on mcprush](https://mcprush.com/badge/cfs-mcp/score.svg)](https://mcprush.com/to/cfs-mcp?ref=badge)

**Archive everything. Load what you need. Unload when done.**

An agent fixes an import bug. Forty turns later it needs the exact output from the old parser. A summary may have kept the conclusion and dropped the line that matters. CFS stores the original records from a reviewed export, keeps a small directory index in the conversation and lets the agent bring back just that line.

In **VFS mode**, the host rebuilds the next model request from the current view. Once the agent releases the record, its temporary copy disappears from later requests. The same record can be mounted again in the same logical session.

![Measured local prompt tokens before, during and after a mount](https://raw.githubusercontent.com/Rreeqqwel/cfs-mcp/v1.0-release/docs/demo.gif)

*One controlled local example. The same prompt with 946 bytes of temporary evidence went from 238 to 449 input tokens and back to 238. The animation renders actual output from [the measurement script](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/scripts/measure.py).*

**1.0.0** · Python package `1.0.0` · [MIT](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/LICENSE) · Experimental, single user, Linux tested

## Try it locally

From the repository root with Python 3.11–3.14 and uv, run

```sh
uv sync --locked
uv run --locked python -I scripts/smoke.py
```

This creates a disposable archive, calls all seven MCP tools, restarts the server, mounts and releases data through the VFS bridge on Linux and compares both exports byte for byte. No model or API key is needed.

Alternatively, install from a checkout with pip

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
cfs-mcp --help
python -I scripts/smoke.py
```

For a downloaded release wheel in the current directory, use an activated environment or uvx

```sh
python -m pip install ./cfs_mcp-1.0.0-py3-none-any.whl
uvx --from ./cfs_mcp-1.0.0-py3-none-any.whl cfs-mcp --help
```

Use local artifacts until the owner publishes the package. Verify checksums against trusted release metadata before installing.

## How it works

```text
Reviewed JSONL + directory plan
       │ checkpoint
       ▼
Immutable CFS1 segments ────────────────► byte-exact export
       │
       ├── directory index ─────────────► retained navigation
       └── selected records ◄── mount / unmount / clear
                 │
                 ▼
Host adapter → current task + later turns + temporary tool result → model
```

A checkpoint appends only the new visible records in VFS mode. The host excludes the archived prefix and resets temporary mounts. The operator controls the checkpoint. No extra model, vector database or summary service is required.

### Example workflow

Follow the [five-minute walkthrough](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/adapters.md) to create the `profile` directory and connect a host. Then use `cfs_view` in OpenCode (exposed as `archive_cfs_view`) or `cfs` in OMP.

| Arguments | Effect on the next request |
|---|---|
| `{"op":"ls"}` | Browse indexed paths and record ranges. |
| `{"op":"search","query":"amber"}` | Find matching IDs without returning source text. |
| `{"op":"mount","paths":["profile"]}` | Load original evidence from that path. |
| `{"op":"status"}` | Check active IDs and byte count. |
| `{"op":"unmount","ids":[1]}` | Release record 1 after using it. |
| `{"op":"mount","ids":[1]}` | Restore the same bytes. |
| `{"op":"clear"}` | Release every temporary record. The index remains. |

Manual is the default. Keep evidence through dependent steps. Record the result you need before releasing its source. OpenCode also offers explicit Scoped and Adaptive policies.

## Compatibility

| Client | Mode | Evidence on Linux |
|---|---|---|
| [OMP 19.6.1](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/adapters.md#omp) | VFS | Complete Responses input with WebSocket continuation disabled. Local wire tests and a short live ChatGPT probe. |
| [OpenCode 2.3.0](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/adapters.md#opencode) | VFS | Loopback Chat Completions gateway. Local llama.cpp streaming across two checkpoints. Tool calls and hard restart verified with a scripted endpoint. |
| [Codex CLI 0.177.3](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/integration.md) | Archive | App-server invoked prepare, compact, verify, search and mount. |
| [Claude Code 2.1.321](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/integration.md) | Archive | CLI invoked prepare, compact and mount with a local scripted Messages API. |
| Generic stdio MCP | Archive | Snapshot, browse, search, restore and export. The host owns context reset. |
| macOS / Windows | Unverified | CI targets both. VFS requires POSIX. No Windows VFS support. |

**Archive mode** returns ordinary tool results that can remain in the conversation. A server alone cannot evict them. See the [tool reference](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/tools.md) and [host configuration](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/integration.md).

## What the tests show

In a directed OMP run with `gpt-6-luna`, the marker appeared in 0 → 1 → 0 → 1 temporary outputs and the final answer passed. The corresponding active input sizes were 3,532 → 4,550 → 3,701 → 4,719 tokens. A separate model-selected retrieval succeeded without voluntary unloading. These are small mechanism tests. We have no evidence of a general advantage over native `/compact`.

To reproduce the local token measurement, install `llama-server`, set `GGUF` to your local Qwen2.5-Coder-1.5B Q4_K_M file and run `uv run --locked python -I scripts/measure.py "$GGUF"`. See [measurements, controls and caveats](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/results.md).

## Limits and privacy

- Byte recovery covers the exact accepted UTF-8 JSONL. It excludes unavailable history, hidden reasoning, unsupported attachments and host metadata excluded during export.
- Archives are plaintext. Keep each session private. Review every source, path label and tool result before making it available to a model.
- Treat archived material as untrusted evidence. Remote providers receive mounted data. Unmount cannot remove quotations, local transcripts, logs or provider caches.
- VFS needs a dedicated, linear session and a compatible full-history transport. Avoid simultaneous native compaction, branching and concurrent provider turns. Users should keep backups.
- Local budgets are estimates. Provider input can grow even after release as conversation history grows. The goal is reversible control of the active window.

[Security](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/SECURITY.md) · [Storage format](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/format.md) · [Release notes](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/release-notes.md) · [Changelog](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/CHANGELOG.md) · [Release procedure](https://github.com/Rreeqqwel/cfs-mcp/blob/v1.0-release/docs/release.md)

<!-- mcp-name: io.github.Rreeqqwel/cfs-mcp -->

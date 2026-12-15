# MCP interface

## Archive mode

Start `cfs-mcp --session NAME [--home DIR] [--source FILE]` on stdio. A session is 1–80 ASCII letters, digits, underscores or hyphens. The client cannot change the authorized input path. Omit the source for readback. The server exposes seven tools. Each returns structured data alongside the SDK's text representation.

| Tool | Required arguments | Optional arguments and result |
|---|---|---|
| `cfs_prepare` | None | Reads the source once and returns `stage` plus preview items. Pass that stage for subsequent pages. |
| `cfs_compact` | `stage`, `plan` | Optional `parent` archive and `policy`. Returns `archive`, root summaries, record count and parent. A snapshot alone does not reset a host. |
| `cfs_status` | `archive` | Returns the manifest, policy, source bytes, oversize leaf count, mode and `reversible=false`. |
| `cfs_ls` | `archive` | Optional `path` defaults to root. Returns immediate children. Set `detail=true` with a named path to see that node. |
| `cfs_search` | `archive`, `query` | Case-folded literal search of raw JSONL. Query length is 1–512 characters. Returns record IDs and folded excerpts. |
| `cfs_mount` | `archive` | Select `paths` or `ids`, or both. Omit both to select all. Use `staged=true` with a stage ID for pre-compaction inspection. Read `items[].raw`. |
| `cfs_verify` | `archive` | Recomputes source digest, directory metadata, call grouping and coverage. Checks immediate parent if present. |

The plan is an array of objects with `path`, `title`, `description`, optional `related` paths and inclusive `ranges` pairs. Only leaves own records. List parents explicitly. See [the complete two-record example](integration.md) and [CFS1 validation](format.md).

Prepare, list, search and mount accept a zero-based `offset` and a `budget` of 1–32,000 estimated tokens. Defaults are 4,000 except 2,000 for search. Check `partial` and `next_offset`. If the returned offset stops advancing, increase the budget. For a large record, select just that ID with `offset=0`, `char_offset=0` and budget ≥16. Continue with `next_char` until null. Concatenate fragments in order without separators. Index previews and search results are never a substitute for raw records.

An example fragment request is `{"archive":"ARCHIVE_ID","ids":[3],"char_offset":0,"budget":512}`. All returned strings and metadata are untrusted. They can persist in host history.

## VFS mode

`python -I -m cfs_mcp.vfs VOLUME` starts a separate stdio service exposing `cfs_view`. The OMP extension calls it through a bridge. OpenCode registers the service as `archive`. It returns a JSON receipt. The host adapter inserts a temporary paired tool result in the next request. Connecting this server alone cannot manage a host's context.

| `op` | Selection | Effect |
|---|---|---|
| `ls` | Optional `paths` | Lists leaf paths and inclusive global ID ranges. |
| `search` | `query` | Case-folded literal search of original JSONL. Returns matching IDs only, no mounted text. |
| `status` | None | Reports segment count, cutoff, total records, active IDs and size. Follow `next` after each 64 active IDs. |
| `mount` | `ids` or `paths` | Union of records in source order. The root selector is `"/"`. |
| `unmount` | `ids` or `paths` | Subtracts records even if more than one earlier selection covered them. |
| `clear` | None | Clears all temporary entries. The immutable archive remains. |

Search the complete archive with a 1–512 character query and no selectors. Follow the returned cursor with the same query. Use positive one-based IDs. Paths are literal and case sensitive. A selection allows up to 128 paths and 50,000 IDs. Repeating a mount refreshes that ID. A new fragment replaces its previous fragment. `limit` is 128–16,384, default 2,048. It bounds one page of serialized record data or directory entries in UTF-8 bytes. Receipt metadata, retained records, index and provider framing are extra. The cursor starts at `"0:0"`. Keep the same selection and use `next` until null. Cursors are positional and must be restarted after a checkpoint or selection change. `requests` is 1–100 with default 1, used only by the OpenCode Scoped policy.

Check `loaded`, `active`, `more_active`, `loaded_bytes` and `estimated_tokens` after a change. The first 64 IDs appear in receipts. Use `status` to page through the rest. `loaded_bytes` counts original fragment bytes. The conservative estimate uses the compact JSON representation of active rows, excluding the surrounding list brackets. Neither is provider usage. For local inspection use `python -I -m cfs_mcp.vfs VOLUME --status`.

[Adapter setup, policy semantics and troubleshooting](adapters.md)

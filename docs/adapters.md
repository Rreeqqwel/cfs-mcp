# Temporary mounts on Linux

Use a virtual environment with the installed wheel or activate `.venv` after `uv sync --locked`. Start in a trusted working directory. Each host session gets a new private CFS_HOME outside the project. Disable native compaction, history pruning and branching. Do not mix the two hosts on one volume.

## Disposable demo

This uses the actual stdio bridge. No model or credentials are required.

```sh
set -eu
umask 077
export CFS_HOME="$(mktemp -d)"
export CFS_PY="$(command -v python)"
export CFS_ARM=D
cd "$CFS_HOME"
printf '%s\n' '{"role":"assistant","content":"Profile amber"}' > delta.jsonl
printf '%s\n' '[{"path":"profile","title":"Profile","description":"Selection","ranges":[[1,1]]}]' > plan.json
python -I -m cfs_mcp.vfs volume --append delta.jsonl --plan plan.json --cut 1 --boundary 'NEXT-01 '
for op in mount unmount mount clear; do
  printf '{"op":"%s","paths":["profile"]}\n' "$op" | python -I -m cfs_mcp.adapters.bridge "$CFS_HOME/volume" D
done
python -I -m cfs_mcp.vfs volume --verify
python -I -m cfs_mcp.vfs volume --export | cmp - delta.jsonl
```

Expect active IDs `[1] → [] → [1] → []`. The comparison is silent. The state change becomes a request change only with a host adapter. For a provider measurement run [the local example](results.md) from the checkout.

## Set up one real session

Start a fresh shell in your trusted working directory and activate the environment. These commands create an empty volume. Save the directory name privately for later use. On restart set CFS_HOME to that same directory. Run only one provider turn at a time.

```sh
umask 077
export CFS_HOME="$(mktemp -d)"
export CFS_PY="$(command -v python)"
export V="$CFS_HOME/volume"
python -I -m cfs_mcp.vfs "$V" --verify
python -I -m cfs_mcp.vfs "$V" --status
```

A checkpoint is an explicit action between completed turns. The helper extracts visible text and supported tool information into JSONL. It omits hidden reasoning, unsupported attachments and host bookkeeping. Review the file privately before accepting it. It may contain sensitive material. The helper verifies the accepted prefix and refuses changed review files. It groups each new turn and its results under a checkpoint directory. To supply your own reviewed records or hierarchy, use the manual method below.

## OMP

Tested with OMP 19.6.1 and full Responses input. Use a configured model and the same adapter at every start. The model example requires an existing subscription and consumes quota. Disable WebSocket continuation before starting. Never use `previous_response_id` or server-managed conversation history. The guard checks the prepared input and invalidates incompatible payloads. Stop on any extension, transport or view error. A host that skips loading the extension may send the original full history.

```sh
export MODEL=openai-codex/gpt-6-luna
export PI_CODEX_WEBSOCKET=0 CFS_ARM=D
adapter="$(python -I -c 'import pathlib,cfs_mcp; print(pathlib.Path(cfs_mcp.__file__).parent/"adapters/omp.ts")')"
mkdir -p "$CFS_HOME/sessions"
omp --offline --no-extensions --no-skills --no-context-files --only-mcp=none --tools=cfs -e "$adapter" --session-dir="$CFS_HOME/sessions" --model="$MODEL"
```

Verify that `cfs` is available. In a first turn ask the agent to choose a profile. Exit after a complete answer. Keep exactly one session file in this directory.

```sh
set -- "$CFS_HOME"/sessions/*.jsonl
test "$#" -eq 1 && test -f "$1"
session="$1"
python -I -m cfs_mcp.adapters.checkpoint "$V" omp "$session" > "$CFS_HOME/review.jsonl"
```

Inspect `review.jsonl` privately. If approved, run

```sh
python -I -m cfs_mcp.adapters.checkpoint "$V" omp "$session" --accept "$CFS_HOME/review.jsonl"
python -I -m cfs_mcp.vfs "$V" --verify
omp --offline --no-extensions --no-skills --no-context-files --only-mcp=none --tools=cfs -e "$adapter" --session-dir="$CFS_HOME/sessions" --resume="$session" --model="$MODEL"
```

Start a new user turn. For example, ask “Use cfs ls and mount the earlier profile decision. Give me the exact choice.” In the next turn ask “Unmount that ID and check status.” Then request the choice again using remount. Repeat the export and accept steps after more completed turns. OMP uses a timestamp cutoff. Use `CFS_ARM=C` only for a retain-until-checkpoint control.

## OpenCode

Tested with OpenCode 2.3.0 and streaming OpenAI-compatible Chat Completions. A messages transform exists in the experimental plugin interface. Its input precedes final serialization. The loopback gateway gives CFS control over the actual outgoing body, response completion and authorization. This path requires no global plugin or changes to your existing client config.

**Terminal one.** Start an authorized tool-capable local backend on port 8080. Replace MODEL_ID with its actual model ID. Use a dedicated private HOME for OpenCode. Record CFS_HOME and the model name for terminal two.

```sh
export MODEL=MODEL_ID
export CLIENT="$CFS_HOME/client"
mkdir -p "$CLIENT/.config/opencode"
python -I -m cfs_mcp.adapters.opencode "$V" "$MODEL" --port 8080 --limit 20 --config "$CLIENT/.config/opencode/opencode.jsonc"
```

For a personal cloud provider replace `--port 8080` with `--upstream "$CHAT_COMPLETIONS_URL" --key-file "$PROVIDER_KEY_FILE"`. Supply a trusted full HTTPS endpoint including the Chat Completions path and a private 0600 file containing just the bearer key. There is no automatic provider discovery or credential copying. The generated config contains only the loopback token. Never print or commit it. The gateway chooses a free loopback port and accepts only the configured model. The cap counts forwarded requests, including failures. It does not cap money or model tokens. Confirm model limits with your provider. For example, the local integration test set `limit` to `{"context":16384,"output":64}` on the model entry in the private OpenCode configuration before the first turn. This was a short transport check. Choose limits appropriate for your model. If you edit the config, remove it privately after shutdown.

**Terminal two.** Activate the same environment. Set CFS_HOME and MODEL to the values used in terminal one. Use a trusted project with no other OpenCode settings, permissions or plugins. Clear unrelated provider variables and avoid inherited XDG directory overrides. Confirm that the gateway has created the config.

```sh
umask 077
export CLIENT="$CFS_HOME/client" V="$CFS_HOME/volume"
test -s "$CLIENT/.config/opencode/opencode.jsonc"
env -i PATH="$PATH" HOME="$CLIENT" LANG=C.UTF-8 opencode run --standalone --format json -m "localcfs/$MODEL" 'Select the amber profile and confirm.'
```

Read the `sessionID` in the events and set `SID` to that value. Wait for a successful final `step_finish`. If a length limit triggers an automatic continuation, wait for the full reply. The helper keeps visible `synthetic` continuation text with the original user turn and preserves its distinct role. An explicit empty assistant response with a successful stop remains empty. A missing result or an incomplete final reply is refused. Export with the same private HOME and working directory.

```sh
env -i PATH="$PATH" HOME="$CLIENT" LANG=C.UTF-8 opencode session export --standalone "$SID" > "$CFS_HOME/session.json"
python -I -m cfs_mcp.adapters.checkpoint "$V" opencode "$CFS_HOME/session.json" > "$CFS_HOME/review.jsonl"
```

After reviewing the visible delta, choose a unique literal prefix for the next prompt. Include the trailing space. It must start exactly one user message. Keep the gateway idle while checkpointing.

```sh
python -I -m cfs_mcp.adapters.checkpoint "$V" opencode "$CFS_HOME/session.json" --accept "$CFS_HOME/review.jsonl" --boundary 'NEXT-01 '
env -i PATH="$PATH" HOME="$CLIENT" LANG=C.UTF-8 opencode run --standalone -s "$SID" -m "localcfs/$MODEL" 'NEXT-01 Use archive_cfs_view to mount the earlier profile and report it.'
env -i PATH="$PATH" HOME="$CLIENT" LANG=C.UTF-8 opencode run --standalone -s "$SID" -m "localcfs/$MODEL" 'Unmount the earlier record and check status.'
```

Use a different prefix after each later checkpoint. Continue with the same SID. The config disables automatic pruning and compaction and allows only archive tools by default. Review permissions before granting any project tools. Protect the volume and client settings from file access.

Ctrl-C or SIGTERM stops the gateway and removes its unchanged generated config. An interrupted process may leave a stale private file. Confirm the old gateway has stopped, move that config aside privately and restart with the same volume, model, HOME and SID. This rotates the token and resets the request cap. Check `--status` after an interrupted stream. Retry from a complete user turn only. Never accept a checkpoint from an incomplete result.

## Policies

- **Manual** is the default. Temporary data persists until unmount, clear or checkpoint. Use the smallest useful selection. Keep the data while computing, save the needed result, then release it when the subtask is finished.
- **Scoped** on OpenCode uses `--policy scoped`. A mount lasts for `requests` completed provider responses, one by default. A remount renews its lifetime.
- **Adaptive** on OpenCode uses `--policy adaptive --budget 8192`. After each completed response it evicts the least recently mounted IDs until the estimated temporary cost is strictly below the threshold. Cost is UTF-8 bytes of a newline, bracketed ID, space and record. This is a conservative proxy. It does not measure the provider's context window.
- **Retain** uses `--retain` on OpenCode or CFS_ARM=C on OMP. Release operations are disabled until checkpoint. Useful as a comparison control.

Automatic eviction does not show that an agent chose to unload. If the view changes concurrently while a response is in flight, the gateway skips automatic expiry for that response to protect new mounts. Requests already sent cannot be changed.

## Manual checkpoints and inspection

For custom hierarchy use `--append DELTA --plan PLAN --cut N` as in the demo. Supply only new UTF-8 JSONL records, a complete local partition starting at 1 and an increasing integer. For OMP use the last archived message timestamp. For OpenCode include `--boundary`. Preserve completed call/result pairs and start with a new user turn. Avoid mixing extraction methods in one volume.

```sh
python -I -m cfs_mcp.vfs "$V" --status
python -I -m cfs_mcp.vfs "$V" --verify
```

The commands report the volume, record count, active IDs and byte sizes without dumping evidence. See [recovery](format.md) and [tool arguments](tools.md).

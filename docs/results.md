# Evidence and limits

## Alpha 2 checks on Linux

The checks below separate provider-reported input from local byte counts. A successful export proves storage fidelity. It says nothing about a particular outgoing model request.

### Short live OMP probes

OMP 19.6.1, openai-codex/gpt-6-luna, low reasoning, WebSocket continuation disabled. A synthetic archived profile contained a number and a marker. A pre-send hook recorded the marker's role. No request in the successful probes contained a previous response ID. Active input per request is OMP input plus cache read and cache write. Neither server internals nor billing are observable.

| Task | Active input per request | Uncached / read cache / generated totals | Wall time | Outcome |
|---|---|---|---:|---|
| Find the result using CFS | 3,510 → 4,531 | 4,713 / 3,328 / 44 | 5.0 s | Chose a path, mounted it and answered 75. No voluntary unload. |
| Directed mount, unmount, remount | 3,532 → 4,550 → 3,701 → 4,719 | 8,426 / 8,076 / 114 | 11.0 s | Marker 0 → 1 → 0 → 1, only as function_call_output. Answer 75 passed. |
| Directed release before answering | 3,514 → 4,528 → 3,675 | 4,878 / 6,839 / 71 | 8.1 s | Marker 0 → 1 → 0. Exact answer failed without remount. |

These probes preceded the final ID-only search option and checkpoint parser checks. The final wheel is exercised with local CLI captures. The initial integration rejected a blank cursor. Two diagnostic attempts did not recover the record. Normalizing the optional OMP field fixed retrieval. The earlier failed answer after directed release also illustrates why the user should keep evidence while it is needed. The 849-token drop in the directed remount probe includes new conversation overhead. It is not a standalone token count of the removed row.

To repeat on a configured subscription, after checking cost and quota, use `python -I scripts/omp_probe.py --model openai-codex/gpt-6-luna --run-live` and optionally `--directed`. The latter requests a fixed action sequence. The CLI time and estimated-cost bounds cannot guarantee a billing limit. Model availability and behavior vary.

### Local controls and host tests

From an installed environment and the checkout run

```sh
python -I scripts/smoke.py
python -I scripts/wire.py
python -I scripts/hosts.py
python -I scripts/measure.py "$GGUF" --all
```

- The smoke test needs only the Python package. The wire test requires OMP and OpenCode. It drives real CLI sessions against scripted streaming endpoints. The same session continues through two checkpoints. Each client sent the original marker 0 → 1 → 0 → 1 → 0 times over a sequence of tool requests. It was absent after restarting and after the second cut. The test checks tool pairing and verifies that untrusted data arrives in a tool result. It cannot assess answer quality.
- In a separate OpenCode 2.3.0 session with the local Qwen model below, an external MCP client selected one 1,062-byte record. At the start of five successive turns the backend reported 1,052 → 1,835 → 1,090 → 1,873 → 1,128 input tokens. Both mounts delivered identical evidence as a tool message. Two checkpoints preserved 14 visible entries in total. This test included a length-limited continuation and explicit empty replies. The first attempt with a longer prompt timed out. The model was limited to 64 output tokens per request in the completed run. This checks transport and storage only. The changing history means these measurements are distinct from the fixed-prompt example.
- The Archive mode checks use the Codex app-server tool API and Claude Code with a local scripted Messages API. These tests require the corresponding CLIs and do not test eviction.
- Measurement uses an installed llama-server and a local Qwen2.5-Coder-1.5B Q4_K_M file. The reference file SHA-256 was a9ccb6be802412e61e1acbee6287a23b11e56e94718560f910075c64b6194910. The backend reported 238 → 449 → 238 → 449 → 238 prompt tokens in each of Manual, Scoped and Adaptive. One synthetic 946-byte record, a fixed prompt, no accumulated conversation and externally scheduled MCP actions isolate the effect of the temporary block. Manual used unmount. Scoped expired after one request. Adaptive used a 64-byte threshold. The 211-token change depends on the model, content and chat template. This small model is excluded from development-quality comparisons.

### Open questions

The earlier transcripts show repeated directory browsing, oversized selections and reliance on explicit release prompts. They cannot establish a model's internal understanding. The interface now reports active IDs, size, continuation and remount guidance. There is still no controlled evidence of sustained independent unloading. Automatic expiry does not count as a model decision. Long paid comparisons were not repeated with uncertain costs and limited quota. Current DotAI access was not verified. No advantage over native compaction is claimed.

## Historical Phase 04 evidence

These aggregates omit paths, identifiers, source text and raw traces. Historical trials used earlier adapter revisions. Release adapters deliver records as untrusted tool output. The earlier token counts do not measure that change.

## Three-way comparison available for one short task

The OMP 19.6.1 pilot used gpt-6-luna on invoice calculation and recovery of a retired export format. Branches shared a 6,890-token starting context. Each continued in one logical session across three tasks and two scheduled cuts. Native used the actual compact RPC with keepRecentTokens lowered to 512 to accept the short input. The table excludes the extra prompted review. Context is per-request input including cache.

| Method | Requests | Mean / peak tokens | Acceptance by stage |
|---|---:|---:|---|
| Native Compact | 20 | 6,627 / 9,334 | 4/6 → 4/7 → 4/9 |
| CFS Mount, retained | 20 | 7,990 / 12,468 | 4/6 → 4/7 → 4/9 |
| CFS Manual Mount/Unmount | 17 | 6,972 / 9,658 | 6/6 → 6/7 → 8/9 |

Manual found the earlier file read and passed both legacy format checks. Retain selected other records. The agent never voluntarily unloaded in the main comparison. A prompted review cleared 3,782 temporary bytes, with total input changing from 9,822 to 8,543 tokens including new history. A separate scripted contract verified remount by digest. No autonomous release and reuse cycle was demonstrated. Checks were added after pilot start. Selection, turn counts and one ambiguous case rule prevent attribution to unmount.

## Long continuation and coverage

The OpenCode 2.3.0 invoice history grew through 7,504 → 14,112 → 20,339 → 25,132 → 34,348 → 36,421 → 42,386 prompt tokens. Seven stages completed before the interrupted eighth. The saved continuation after archiving 80 records reached 4,580 → 10,718 → 14,314 tokens. The model read working files and browsed the index three times. Provider rejections interrupted the task before a mount was delivered. Earlier GLM transport checks were directed and rate limited. No stable second development model or controlled spend for a new series was established. Queue and path migration snapshots were too short for the target study. Weak-model runs are excluded from development comparisons.

## Offline checks on copied checkpoints

The same controller selected record 1 at each mount. Values are original text bytes in temporary tool output at baseline, mount, release, remount and release. Retain skips release. This excludes index, serialization and conversation overhead.

| Project | Export bytes | Retain | Manual |
|---|---:|---|---|
| Invoice | 273,304 | 0 → 483 → 483 → 483 → 483 | 0 → 483 → 0 → 483 → 0 |
| Queue | 3,617 | 0 → 324 → 324 → 324 → 324 | 0 → 324 → 0 → 324 → 0 |
| Paths | 3,757 | 0 → 354 → 354 → 354 → 354 | 0 → 354 → 0 → 354 → 0 |

All exports remained byte-identical. Native has no corresponding temporary block. These traces measure mechanics only. The original Phase 04 captures used a rejecting stub, so no successful generation or provider cache behavior is inferred. The three-project, two-model long-context comparison remains open. No superiority over native compaction is established.

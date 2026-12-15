"""Optional capped synthetic OMP probe. Uses the caller's configured subscription."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cfs_mcp
from cfs_mcp.vfs import Volume


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--run-live", action="store_true", required=True)
    parser.add_argument("--directed", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        h = Path(d)
        (h / "sessions").mkdir()
        (h / "repo").mkdir()
        (h / "tools.yml").write_text("tools:\n  approval:\n    cfs: allow\n")
        adapter = Path(cfs_mcp.__file__).parent / "adapters/omp.ts"
        trace = h / "observe.ts"
        trace.write_text("""import fs from "node:fs";
export default function(pi){
pi.on("before_provider_request",({payload:p})=>{
 const input=p.input??[];
 const roles=input.filter(m=>JSON.stringify(m).includes("EVIDENCE_X73")).map(m=>m.type??m.role);
 const row={bytes:Buffer.byteLength(JSON.stringify(p)),previous:!!p.previous_response_id,roles};
 fs.appendFileSync(process.env.CFS_HOME+"/trace",JSON.stringify(row)+"\\n");
});
}""")
        v = Volume(h / "volume")
        raw = (
            json.dumps(
                dict(
                    role="assistant",
                    content="EVIDENCE_X73: The retired profile has 83 checks. "
                    + "x " * 900,
                )
            )
            + "\n"
        ).encode()
        v.append(
            raw,
            [
                dict(
                    path="legacy/checks",
                    title="Checks",
                    description="Retired profile",
                    ranges=[[1, 1]],
                ),
                dict(
                    path="legacy", title="Legacy", description="Earlier configuration"
                ),
            ],
            1,
        )
        cmd = [
            "omp",
            "-p",
            "--mode=json",
            "--no-context-files",
            "--no-extensions",
            "--no-skills",
            "--offline",
            "--only-mcp=none",
            "--tools=cfs",
            "-e",
            str(adapter),
            "-e",
            str(trace),
            "--config=" + str(h / "tools.yml"),
            "--model=" + args.model,
            "--thinking=low",
            "--max-time=30",
            "--max-cost=0.003",
            "--session-dir=" + str(h / "sessions"),
        ]
        prompt = "From the archived legacy checks, how many checks remain if eight are removed? Use only CFS and reply with the number alone. Never repeat evidence text."
        if args.directed:
            prompt = "Call CFS three times in order, never in parallel: mount ID 1, unmount ID 1, then mount ID 1 again. Then reply with the retired check count minus eight as a number alone. Never quote evidence."
        start = time.monotonic()
        result = subprocess.run(
            cmd + [prompt],
            cwd=h / "repo",
            env=dict(
                PATH=os.environ["PATH"],
                HOME=os.environ["HOME"],
                LANG="C.UTF-8",
                PI_CODEX_WEBSOCKET="0",
                CFS_PY=sys.executable,
                CFS_HOME=d,
            ),
            capture_output=True,
            timeout=70,
        )
        rows = (
            [json.loads(line) for line in (h / "trace").read_text().splitlines()]
            if (h / "trace").exists()
            else []
        )
        print(
            "model",
            args.model,
            "directed",
            args.directed,
            "exit",
            result.returncode,
            "seconds",
            round(time.monotonic() - start, 1),
        )
        print("outgoing", rows)
        answer = False
        for file in (h / "sessions").glob("*.jsonl"):
            for e in map(json.loads, file.read_bytes().splitlines()):
                m = e.get("message", {})
                if m.get("role") != "assistant":
                    continue
                u = m.get("usage", {})
                counts = [
                    u.get(k, 0) for k in ("input", "cacheRead", "cacheWrite", "output")
                ]
                ops = [
                    (
                        b.get("name"),
                        {
                            k: v
                            for k, v in b["arguments"].items()
                            if k in ["op", "ids", "limit", "cursor", "paths"]
                        },
                    )
                    for b in m["content"]
                    if b["type"] == "toolCall"
                ]
                answer = any(b.get("text", "").strip() == "75" for b in m["content"])
                print(
                    "active",
                    sum(counts[:3]),
                    "input/cache/read-write/output",
                    counts,
                    "ops",
                    ops,
                    "answer_ok",
                    answer,
                    "stop",
                    m.get("stopReason"),
                )
        assert (
            not result.returncode
            and answer
            and any(row["roles"] for row in rows)
            and (
                not args.directed
                or [bool(r["roles"]) for r in rows] == [False, True, False, True]
            )
            and all(
                not row["previous"] and row["roles"] in ([], ["function_call_output"])
                for row in rows
            )
        )


if __name__ == "__main__":
    main()

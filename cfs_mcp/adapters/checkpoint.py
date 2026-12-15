"""Extract a reviewable visible delta from one completed, linear host session."""

import argparse
import sys
from pathlib import Path

from cfs_mcp.archive import MAX, MB, check, decode, dump, sha
from cfs_mcp.files import read
from cfs_mcp.vfs import Volume


def omp(raw):
    last = None
    session = None
    for line in raw.split(b"\n"):
        if not line:
            continue
        e = decode(line)
        kind = e["type"]
        if kind == "session":
            check(not session, "Multiple sessions")
            session = sha(e["id"].encode())
            continue
        if kind in ("compaction", "branch_summary"):
            raise ValueError("Use an uncompacted linear OMP session")
        if "id" in e and "parentId" in e:
            check(not last or e["parentId"] == last, "Branched session")
            last = e["id"]
        if kind != "message":
            continue
        m = e["message"]
        role = m["role"]
        check(
            session and role in ("user", "assistant", "toolResult"),
            "Unsupported OMP message",
        )
        blocks = m["content"]
        if isinstance(blocks, str):
            blocks = [dict(type="text", text=blocks)]
        parts = [
            {k: b[k] for k in ("type", "text", "id", "name", "arguments") if k in b}
            for b in blocks
            if b["type"] in ("text", "toolCall")
        ]
        check(parts, "No visible content. Review and use manual JSONL.")
        item = dict(session=session, role=role, content=parts)
        if role == "toolResult":
            item.update(toolName=m["toolName"], toolCallId=m["toolCallId"])
        yield m["timestamp"], item, m.get("stopReason") == "stop"


def opencode(raw):
    export = decode(raw)
    session = sha(export["info"]["id"].encode())
    for i, m in enumerate(export["messages"], 1):
        role = m["type"]
        if role == "idle":
            continue
        check(
            role in ("user", "assistant", "synthetic"),
            "Unsupported OpenCode entry. Use manual JSONL.",
        )
        parts = []
        # OpenCode inserts a visible synthetic prompt when continuing after
        # a length stop. Keep its original role inside the same user turn.
        if role in ("user", "synthetic"):
            check(isinstance(m.get("text"), str), "Expected visible OpenCode text")
            parts.append(dict(type="text", text=m["text"]))
        for block in m.get("content", []):
            if block["type"] == "text":
                parts.append(dict(type="text", text=block["text"]))
            if block["type"] == "tool":
                state = block["state"]
                check(
                    state.get("status") in ("completed", "error", "success", "failed"),
                    "Unfinished tool",
                )
                visible = {
                    k: state[k]
                    for k in ("status", "input", "output", "error")
                    if k in state
                }
                if "content" in state:
                    visible["content"] = [
                        dict(type="text", text=piece["text"])
                        for piece in state["content"]
                        if piece.get("type") == "text"
                    ]
                check(
                    any(k in visible for k in ("content", "output", "error")),
                    "Unsupported tool result. Review and use manual JSONL.",
                )
                parts.append(
                    dict(type="tool", name=block["name"], id=block["id"], state=visible)
                )
        # An immediate end-of-sequence can produce a completed, empty
        # assistant entry. Do not equate filtered or interrupted data with it.
        empty_stop = (
            role == "assistant" and m.get("finish") == "stop" and m.get("content") == []
        )
        check(parts or empty_stop, "No visible content. Review and use manual JSONL.")
        yield (
            i,
            dict(session=session, role=role, content=parts),
            m.get("finish") == "stop",
        )


def extract(volume, source, host):
    raw = read(source, 64 * MB)
    check(host in ("omp", "opencode"), "Unknown host")
    check(host != "omp" or raw.count(b"\n") <= 150000, "Session export too large")
    rows = list((omp if host == "omp" else opencode)(raw))
    check(
        rows and rows[-1][1]["role"] == "assistant" and rows[-1][2],
        "Finish the assistant turn first",
    )
    previous = volume.operate("status")
    base = previous["records"]
    check(base < len(rows), "No new records")
    check(
        all(t > previous["cut"] for t, _, _ in rows[base:]),
        "Ambiguous checkpoint timestamps",
    )
    check(
        rows[base][1]["role"] == "user" and rows[base][0] > previous["cut"],
        "Expected a new user turn after the cut",
    )
    data = [(dump(m) + "\n").encode() for _, m, _ in rows]
    check(
        b"".join(data[:base]) == b"".join(volume.export()),
        "Session prefix changed. Check volume and export.",
    )
    delta = b"".join(data[base:])
    check(len(delta) <= MAX, "Split the delta with manual JSONL")
    root = f"checkpoint-{previous['segments'] + 1}"
    plan = [dict(path=root, title=root, description="Visible history")]
    turns = [j for j, (_, m, _) in enumerate(rows[base:], 1) if m["role"] == "user"]
    for start, end in zip(turns, turns[1:] + [len(rows) - base + 1]):
        name = f"turn-{base + start}"
        plan.append(
            dict(
                path=f"{root}/{name}",
                title=name,
                description="User turn and results",
                ranges=[[start, end - 1]],
            )
        )
    return delta, plan, max(t for t, _, _ in rows), base


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("volume", type=Path)
    parser.add_argument("host", choices=["omp", "opencode"])
    parser.add_argument("source", type=Path)
    parser.add_argument("--boundary", help="Unique prefix of the next OpenCode turn")
    parser.add_argument(
        "--accept",
        type=Path,
        help="Append only if the reviewed JSONL matches the current delta",
    )
    args = parser.parse_args()
    volume = Volume(args.volume)
    delta, plan, cut, base = extract(volume, args.source, args.host)
    if not args.accept:
        sys.stdout.buffer.write(delta)
        return
    if args.host == "opencode" and not args.boundary:
        parser.error("Provide --boundary for the next OpenCode prompt")
    check(
        read(args.accept, MAX) == delta,
        "Review file differs. Re-export or use manual --append.",
    )
    print(volume.append(delta, plan, cut, boundary=args.boundary, expected_count=base))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError, AttributeError) as e:
        raise SystemExit(f"CFS checkpoint: {e}") from None

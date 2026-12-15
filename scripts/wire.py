"""Install wheel first. Exercise real CLI processes against a scripted loopback transport."""

import json
import os
import subprocess as sp
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cfs_mcp
from cfs_mcp.vfs import Volume


def encode(o):
    return json.dumps(o, separators=(",", ":")).encode()


def responses(op, seq):
    item = (
        dict(
            id=f"fc_{seq}",
            type="function_call",
            call_id=f"call_{seq}",
            name="cfs",
            arguments="",
            status="in_progress",
        )
        if op
        else dict(
            id=f"msg_{seq}",
            type="message",
            role="assistant",
            content=[],
            status="in_progress",
        )
    )
    r = dict(
        id=f"resp_{seq}",
        object="response",
        status="in_progress",
        model="mock",
        output=[],
        created_at=1,
    )
    yield dict(type="response.created", response=r)
    yield dict(type="response.output_item.added", output_index=0, item=item)
    ref = dict(output_index=0, item_id=item["id"])
    if op:
        args = json.dumps(dict(op=op, ids=[1], paths=[], cursor="", limit=2048))
        yield dict(type="response.function_call_arguments.delta", delta=args, **ref)
        yield dict(type="response.function_call_arguments.done", arguments=args, **ref)
        item["arguments"] = args
    else:
        text = dict(type="output_text", text="OK", annotations=[])
        yield dict(
            type="response.content_part.added",
            content_index=0,
            part=dict(text, text=""),
            **ref,
        )
        yield dict(
            type="response.output_text.delta", content_index=0, delta="OK", **ref
        )
        yield dict(type="response.output_text.done", content_index=0, text="OK", **ref)
        yield dict(type="response.content_part.done", content_index=0, part=text, **ref)
        item["content"] = [text]
    item["status"] = "completed"
    yield dict(type="response.output_item.done", output_index=0, item=item)
    yield dict(
        type="response.completed",
        response=dict(
            r,
            status="completed",
            output=[item],
            usage=dict(input_tokens=10, output_tokens=2, total_tokens=12),
        ),
    )


def chat(op, seq):
    delta = dict(role="assistant")
    if op:
        delta["tool_calls"] = [
            dict(
                index=0,
                id=f"call_{seq}",
                type="function",
                function=dict(
                    name="archive_cfs_view", arguments=json.dumps(dict(op=op, ids=[1]))
                ),
            )
        ]
    else:
        delta["content"] = "OK"
    for d, reason in [(delta, None), ({}, "tool_calls" if op else "stop")]:
        yield dict(
            id=f"chatcmpl-{seq}",
            object="chat.completion.chunk",
            created=1,
            model="mock",
            choices=[dict(index=0, delta=d, finish_reason=reason)],
        )


class Capture(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        omp = "input" in body
        main = any(x in str(body) for x in ["BEGIN_101", "NEXT_202", "THIRD_303"])
        op = None
        if main:
            self.server.rows.append(body)
            if not omp:
                assert self.headers.get("Authorization") == "Bearer synthetic-provider"
            if self.server.ops:
                op = self.server.ops.pop(0)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if omp:
            for n, obj in enumerate(responses(op, len(self.server.rows))):
                self.wfile.write(
                    b"event: "
                    + obj["type"].encode()
                    + b"\ndata: "
                    + encode(dict(obj, sequence_number=n))
                    + b"\n\n"
                )
        else:
            for obj in chat(op, len(self.server.rows)):
                self.wfile.write(b"data: " + encode(obj) + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")


def run(client, h, server):
    print("testing", client, flush=True)
    env = dict(
        PATH=os.environ["PATH"],
        HOME=str(h),
        LANG="C.UTF-8",
        CFS_HOME=str(h),
        CFS_PY=sys.executable,
        PI_CODEX_WEBSOCKET="0",
        OPENAI_API_KEY="synthetic-local",
    )
    repo = h / "repo"
    repo.mkdir(parents=True)
    v = Volume(h / "volume")
    v.verify()
    proxy = None
    sid = None
    server.ops = []
    server.rows = []
    if client == "omp":
        cfg = h / ".omp/agent"
        cfg.mkdir(parents=True)
        model = dict(
            id="mock", name="mock", input=["text"], contextWindow=128000, maxTokens=2048
        )
        local = dict(
            baseUrl=f"http://127.0.0.1:{server.server_port}/v1",
            api="openai-responses",
            apiKey="OPENAI_API_KEY",
            models=[model],
        )
        (cfg / "models.yml").write_bytes(encode(dict(providers=dict(localmock=local))))
        (h / "tools.yml").write_text("tools:\n  approval:\n    cfs: allow\n")
        (h / "sessions").mkdir()
        adapter = Path(cfs_mcp.__file__).parent / "adapters/omp.ts"
        cmd = [
            "omp",
            "-p",
            "--offline",
            "--no-extensions",
            "--no-context-files",
            "--no-skills",
            "--only-mcp=none",
            "--tools=cfs",
            "-e",
            str(adapter),
            "--model=localmock/mock",
            "--max-time=50",
            "--session-dir=" + str(h / "sessions"),
            "--config=" + str(h / "tools.yml"),
        ]
    else:
        key = h / "key"
        key.write_text("synthetic-provider")
        key.chmod(0o600)
        cfg = h / ".config/opencode"
        cfg.mkdir(parents=True, mode=0o700)
        client_config = cfg / "opencode.jsonc"

        def launch():
            p = sp.Popen(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "cfs_mcp.adapters.opencode",
                    str(v.home),
                    "mock",
                    "--port",
                    str(server.server_port),
                    "--key-file",
                    str(key),
                    "--config",
                    str(client_config),
                ],
                env=env,
                cwd=repo,
            )
            for _ in range(150):
                if client_config.exists():
                    break
                if p.poll() is not None:
                    raise RuntimeError("Gateway failed to start")
                time.sleep(0.1)
            else:
                p.terminate()
                p.wait(timeout=10)
                raise TimeoutError("Missing gateway configuration")
            assert key.read_bytes() not in client_config.read_bytes()
            return p

        proxy = launch()
        cmd = [
            "opencode",
            "run",
            "--standalone",
            "--format",
            "json",
            "-m",
            "localcfs/mock",
        ]
    try:
        for i, prompt in enumerate(
            [
                "BEGIN_101 old message",
                "NEXT_202 continue",
                "Resume work",
                "THIRD_303 done",
            ]
        ):
            if i == 1:
                if client == "omp":
                    (session,) = (h / "sessions").glob("*.jsonl")
                    cmd += ["--resume=" + str(session)]
                else:
                    cmd += ["-s", sid]
                    session = h / "export.json"

                def checkpoint(prefix):
                    if client == "opencode":
                        session.write_bytes(
                            sp.check_output(
                                ["opencode", "session", "export", "--standalone", sid],
                                env=env,
                                cwd=repo,
                                timeout=35,
                            )
                        )
                    args = [
                        sys.executable,
                        "-I",
                        "-m",
                        "cfs_mcp.adapters.checkpoint",
                        str(v.home),
                        client,
                        str(session),
                    ]
                    reviewed = h / "review.jsonl"
                    reviewed.write_bytes(sp.check_output(args, cwd=repo, env=env))
                    sp.check_output(
                        args + ["--accept", str(reviewed), "--boundary", prefix],
                        cwd=repo,
                        env=env,
                    )
                    delta = reviewed.read_bytes()
                    assert list(v.export())[-1] == delta
                    if prefix == "THIRD_303 ":
                        assert (
                            delta.count(b"loaded_bytes") == 4 and b"unmount" in delta
                        ), "Missing visible tool output"
                    assert v.verify()["segments"] == (
                        2 if prefix == "THIRD_303 " else 1
                    )

                checkpoint("NEXT_202 ")
                server.ops = ["mount", "unmount", "mount", "clear"]
            if i == 2 and proxy:
                # A hard crash leaves an older private config at the original path.
                proxy.kill()
                proxy.wait(timeout=10)
                client_config.rename(cfg / "stale-config")
                proxy = launch()
            if i == 3:
                checkpoint("THIRD_303 ")
            start = len(server.rows)
            r = sp.run(
                cmd + [prompt], cwd=repo, env=env, capture_output=True, timeout=80
            )
            print(
                client,
                i,
                "exit",
                r.returncode,
                "requests",
                len(server.rows) - start,
                "ops left",
                len(server.ops),
                flush=True,
            )
            assert r.returncode == 0 and b"OK" in r.stdout
            if client == "opencode":
                events = [
                    json.loads(line)
                    for line in r.stdout.splitlines()
                    if line.startswith(b"{")
                ]
                sid = sid or events[-1]["sessionID"]
                assert all(e.get("sessionID") == sid for e in events)
                assert events[-1]["type"] == "step_finish"
            elif i:
                assert list((h / "sessions").glob("*.jsonl")) == [session]
            if not i:
                assert start == 0 and len(server.rows) == 1
                continue
            trace = []
            evidence = []
            for body in server.rows[start:]:
                assert not body.get("previous_response_id")
                rows = body.get("messages", body.get("input"))
                assert ("NEXT_202" in str(rows)) == (i != 3)
                roles = [
                    m.get("role", m.get("type")) for m in rows if "BEGIN_101" in str(m)
                ]
                trace.append(len(roles))
                if roles:
                    (row,) = [m for m in rows if "BEGIN_101" in str(m)]
                    block = row.get("content") if proxy else row["output"]
                    if isinstance(block, list):
                        block = "".join(p.get("text", "") for p in block)
                    mounted = json.loads(block)["records"]
                    assert mounted == [
                        [1, next(v.export()).splitlines(keepends=True)[0].decode()]
                    ]
                    evidence.append(mounted)
                assert not roles or roles == [
                    "tool" if proxy else "function_call_output"
                ]
                if proxy:
                    calls = [c["id"] for m in rows for c in m.get("tool_calls", [])]
                    results = [m["tool_call_id"] for m in rows if m["role"] == "tool"]
                else:
                    calls = [
                        m["call_id"] for m in rows if m.get("type") == "function_call"
                    ]
                    results = [
                        m["call_id"]
                        for m in rows
                        if m.get("type") == "function_call_output"
                    ]
                assert calls == results and calls
            if i == 1:
                assert len(evidence) == 2 and evidence[0] == evidence[1]
            print("marker count", trace, flush=True)
            assert trace == ([0, 1, 0, 1, 0] if i == 1 else [0])
    finally:
        if proxy:
            proxy.terminate()
            proxy.wait()


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as d,
        ThreadingHTTPServer(("127.0.0.1", 0), Capture) as server,
    ):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for client in sys.argv[1:] or ["omp", "opencode"]:
            run(client, Path(d) / client, server)
        server.shutdown()

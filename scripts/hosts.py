"""Local Archive mode checks with Codex app-server and Claude Code CLI. No model credentials."""

import json
import os
import subprocess as sp
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cfs_mcp.archive import Store, sha

RAW = b'{"role":"user","content":"CFS_TEST_794"}\r\n'
PLAN = [dict(path="profile", title="Profile", description="Test", ranges=[[1, 1]])]


def codex(h, env, config):
    env["CODEX_HOME"] = str(h / "codex")
    Path(env["CODEX_HOME"]).mkdir()
    (Path(env["CODEX_HOME"]) / "config.toml").write_text(
        "[mcp_servers.cfs]\n"
        + "".join(k + " = " + json.dumps(v) + "\n" for k, v in config.items())
    )
    proc = sp.Popen(
        ["codex", "app-server"],
        cwd=h,
        env=env,
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
        text=True,
    )
    timer = threading.Timer(45, proc.kill)
    timer.start()

    def rpc(method, params, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            msg["id"] = 7
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
        if notify:
            return
        for line in proc.stdout:
            response = json.loads(line)
            if response.get("id") == 7:
                if "error" in response:
                    raise RuntimeError(response["error"]["message"][:200])
                return response["result"]
        raise RuntimeError("Codex stopped")

    try:
        rpc(
            "initialize",
            dict(
                clientInfo=dict(name="cfs_test", version="1"),
                capabilities=dict(experimentalApi=True),
            ),
        )
        rpc("initialized", {}, True)
        tid = rpc(
            "thread/start", dict(cwd=str(h), ephemeral=True, sandbox="read-only")
        )["thread"]["id"]

        def call(name, **args):
            r = rpc(
                "mcpServer/tool/call",
                dict(server="cfs", threadId=tid, tool="cfs_" + name, arguments=args),
            )
            assert not r.get("isError")
            return r["structuredContent"]

        stage = call("prepare")["stage"]
        key = call("compact", stage=stage, plan=PLAN)["archive"]
        assert call("verify", archive=key)["verified"]
        assert call("search", archive=key, query="TEST_794")["total"] == 1
        assert call("mount", archive=key, ids=[1])["items"][0]["raw"].encode() == RAW
        print("Codex prepare/compact/verify/search/mount OK", flush=True)
    finally:
        timer.cancel()
        proc.terminate()
        proc.wait(timeout=10)


class Messages(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s = self.server
        names = [
            t["name"] for t in req.get("tools", []) if t["name"].startswith("mcp__cfs")
        ]
        if not names or "CFS_LOCAL_TASK" not in str(req["messages"]):
            self.send_error(400)
            return
        i = s.step
        s.step += 1
        print("Claude step", i, "CFS tools", len(names), flush=True)
        if i == 0:
            op, args = "prepare", {}
        elif i == 1:
            op, args = "compact", dict(stage=sha(RAW), plan=PLAN)
        else:
            keys = list(s.store.root.glob("*.cfs"))
            if not keys:
                self.send_error(400)
                return
            op, args = "mount", dict(archive=keys[0].stem, ids=[1])
        if i < 3:
            name = "mcp__cfs__cfs_" + op
            assert name in names
            block = dict(type="tool_use", id="toolu_demo" + str(i), name=name, input={})
            delta = dict(type="input_json_delta", partial_json=json.dumps(args))
        else:
            s.ok = "CFS_TEST_794" in str(req["messages"][-1])
            block = dict(type="text", text="")
            delta = dict(type="text_delta", text="OK")
        initial = dict(
            type="message",
            id="msg_demo" + str(i),
            model=req["model"],
            role="assistant",
            content=[],
            stop_reason=None,
            stop_sequence=None,
            usage=dict(input_tokens=10, output_tokens=1),
        )
        events = [
            dict(type="message_start", message=initial),
            dict(type="content_block_start", index=0, content_block=block),
            dict(type="content_block_delta", index=0, delta=delta),
            dict(type="content_block_stop", index=0),
            dict(
                type="message_delta",
                delta=dict(
                    stop_reason="tool_use" if i < 3 else "end_turn", stop_sequence=None
                ),
                usage=dict(output_tokens=4),
            ),
            dict(type="message_stop"),
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for e in events:
            self.wfile.write(
                ("event: " + e["type"] + "\ndata: " + json.dumps(e) + "\n\n").encode()
            )


def claude(h, env, config):
    with ThreadingHTTPServer(("127.0.0.1", 0), Messages) as s:
        s.store = Store(h, "smoke")
        s.step = 0
        s.ok = False
        threading.Thread(target=s.serve_forever, daemon=True).start()
        env.update(
            ANTHROPIC_API_KEY="synthetic-local",
            ANTHROPIC_BASE_URL=f"http://127.0.0.1:{s.server_port}",
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
            ENABLE_TOOL_SEARCH="false",
        )
        cfg = json.dumps(dict(mcpServers=dict(cfs=config)))
        r = sp.run(
            [
                "claude",
                "--bare",
                "--no-session-persistence",
                "--strict-mcp-config",
                "--mcp-config",
                cfg,
                "--tools",
                "",
                "--allowedTools",
                "mcp__cfs__cfs_prepare",
                "mcp__cfs__cfs_compact",
                "mcp__cfs__cfs_mount",
                "-p",
                "CFS_LOCAL_TASK",
            ],
            env=env,
            cwd=h,
            capture_output=True,
            timeout=50,
        )
        s.shutdown()
        print("Claude exit", r.returncode, "steps", s.step, flush=True)
        assert s.ok and s.step == 4 and not r.returncode and b"OK" in r.stdout
        print("Claude prepare/compact/mount OK")


if __name__ == "__main__":
    for name in sys.argv[1:] or ["codex", "claude"]:
        with tempfile.TemporaryDirectory() as d:
            h = Path(d)
            source = h / "demo.jsonl"
            source.write_bytes(RAW)
            env = dict(HOME=d, PATH=os.environ["PATH"], LANG="C.UTF-8")
            config = dict(
                command=str(Path(sys.executable).with_name("cfs-mcp")),
                args=["--session", "smoke", "--home", d, "--source", str(source)],
            )
            {"codex": codex, "claude": claude}[name](h, env, config)

"""Measure temporary context with actual llama.cpp usage. No remote endpoint."""

import argparse
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from cfs_mcp.adapters.opencode import Gateway, Handler
from cfs_mcp.archive import dump
from cfs_mcp.vfs import Volume


def send(port, token, body):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=90)
    try:
        c.request(
            "POST",
            "/v1/chat/completions",
            dump(body).encode(),
            {"Content-Type": "application/json", "Authorization": "Bearer " + token},
        )
        r = c.getresponse()
        data = r.read()
        if r.status != 200:
            raise RuntimeError(f"Chat Completions failed (HTTP {r.status})")
        return json.loads(data)["usage"]["prompt_tokens"]
    finally:
        c.close()


def measure(root, port, policy):
    with Gateway(("127.0.0.1", 0), Handler) as g:
        g.volume = Volume(root / policy)
        g.token = os.urandom(24).hex()
        g.model = "cfs-demo"
        g.key = None
        g.connect = lambda: http.client.HTTPConnection("127.0.0.1", port, timeout=90)
        g.endpoint = "/v1/chat/completions"
        g.policy = policy
        g.remaining = 5
        g.budget = 64
        raw = (
            dump(dict(role="assistant", content="Use profile amber. " * 48)) + "\n"
        ).encode()
        g.volume.append(
            raw,
            [
                dict(
                    path="profile", title="Profile", description="Test", ranges=[[1, 1]]
                )
            ],
            1,
            boundary="NEXT ",
        )
        thread = threading.Thread(target=g.serve_forever, daemon=True)
        thread.start()
        body = dict(
            model=g.model,
            stream=False,
            temperature=0,
            max_tokens=1,
            messages=[
                dict(role="user", content="Prior task"),
                dict(role="user", content="NEXT Reply OK."),
            ],
            tools=[
                dict(
                    type="function",
                    function=dict(
                        name="archive_cfs_view",
                        description="Context archive",
                        parameters=dict(
                            type="object", properties=dict(op=dict(type="string"))
                        ),
                    ),
                )
            ],
        )
        sizes = []
        try:
            for op in ["status", "mount", "unmount", "mount", "unmount"]:
                if policy != "manual" and op == "unmount":
                    op = "status"
                result = subprocess.check_output(
                    [
                        sys.executable,
                        "-I",
                        "-m",
                        "cfs_mcp.adapters.bridge",
                        str(g.volume.home),
                        "D",
                    ],
                    input=dump(dict(op=op, ids=[1])).encode(),
                )
                state = json.loads(result)
                n = send(g.server_port, g.token, body)
                sizes.append(n)
                print(
                    f"{policy:10} {op:9} {state['loaded_bytes']:4} bytes  {n:4} prompt tokens",
                    flush=True,
                )
            assert sizes[0] == sizes[2] == sizes[4] < sizes[1] == sizes[3], sizes
            assert b"".join(g.volume.export()) == raw
            print(
                f"Released {sizes[1] - sizes[2]} prompt tokens. Byte-exact export OK.",
                flush=True,
            )
        finally:
            g.shutdown()
            thread.join()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("gguf", type=Path)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        p = subprocess.Popen(
            [
                "llama-server",
                "-m",
                str(args.gguf.absolute()),
                "--alias",
                "cfs-demo",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "-c",
                "8192",
                "-np",
                "1",
                "--jinja",
                "-t",
                "4",
            ],
            cwd=d,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(120):
                if p.poll() is not None:
                    raise RuntimeError(
                        "llama-server failed. Check GGUF path and server version."
                    )
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                try:
                    c.request("GET", "/health")
                    if c.getresponse().status == 200:
                        break
                except OSError:
                    pass
                finally:
                    c.close()
                time.sleep(0.5)
            else:
                raise TimeoutError("llama-server unavailable")
            for mode in ["manual", "scoped", "adaptive"] if args.all else ["manual"]:
                measure(Path(d), port, mode)
        finally:
            p.terminate()
            p.wait(timeout=20)


if __name__ == "__main__":
    main()

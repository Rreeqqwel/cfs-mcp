"""Smoke-test the installed distribution from an unrelated directory."""

import asyncio
import json
import os
import subprocess
import sys
import sysconfig
import tempfile
from importlib.metadata import version
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

RAW = b'{"role":"user","content":"Use amber."}\r\n{"role":"assistant","content":"Confirmed."}\n'
PLAN = [dict(path="profile", title="Profile", description="Test", ranges=[[1, 2]])]


async def main():
    assert version("cfs-mcp") == "0.3.0a2"
    exe = Path(sysconfig.get_path("scripts")) / (
        "cfs-mcp.exe" if os.name == "nt" else "cfs-mcp"
    )
    with tempfile.TemporaryDirectory() as d:
        h = Path(d)
        source = h / "demo.jsonl"
        source.write_bytes(RAW)
        opts = ["--home", str(h / "private"), "--session", "demo"]
        for first in [True, False]:
            args = opts + (["--source", str(source)] if first else [])
            params = StdioServerParameters(command=str(exe), args=args, cwd=h)
            async with stdio_client(params) as streams, ClientSession(*streams) as c:
                await c.initialize()

                async def call(name, **kwargs):
                    result = await c.call_tool("cfs_" + name, kwargs)
                    assert not result.isError, result.content
                    return result.structuredContent

                assert len((await c.list_tools()).tools) == 7
                if first:
                    stage = (await call("prepare"))["stage"]
                    key = (await call("compact", stage=stage, plan=PLAN))["archive"]
                assert (await call("status", archive=key))["records"] == 2
                assert (await call("verify", archive=key))["verified"]
                assert (await call("ls", archive=key))["total"] == 1
                assert (await call("search", archive=key, query="amber"))["total"] == 1
                result = await call("mount", archive=key, ids=[1, 2])
                assert "".join(r["raw"] for r in result["items"]).encode() == RAW
        out = h / "export"
        subprocess.run(
            [exe, *opts, "--export", key, "--output", out], cwd=h, check=True
        )
        assert out.read_bytes() == RAW
        print("Archive mode OK. Seven tools, restart, exact export.")
        if os.name != "posix":
            return
        vol = h / "volume"
        plan = h / "plan.json"
        plan.write_text(json.dumps(PLAN))

        def run(module, *args, data=None):
            return subprocess.check_output(
                [sys.executable, "-I", "-m", "cfs_mcp." + module, *args],
                input=data,
                cwd=h,
                timeout=25,
            )

        for module in ("vfs", "adapters.checkpoint", "adapters.opencode"):
            run(module, "--help")
        run(
            "vfs",
            vol,
            "--append",
            source,
            "--cut",
            "1",
            "--plan",
            plan,
            "--boundary",
            "NEXT ",
        )
        search = run(
            "adapters.bridge", vol, "D", data=b'{"op":"search","query":"amber"}'
        )
        assert json.loads(search)["ids"] == [1] and b"amber" not in search
        for op, active in zip(["mount", "unmount", "mount", "clear"], [2, 0, 2, 0]):
            receipt = run(
                "adapters.bridge",
                vol,
                "D",
                data=json.dumps(dict(op=op, paths=["profile"])).encode(),
            )
            assert json.loads(receipt)["loaded"] == active
            assert json.loads(run("vfs", vol, "--status"))["loaded"] == active
        assert run("vfs", vol, "--export") == RAW
        print("VFS OK. Checkpoint, mount, unmount, remount, clear, exact export.")


if __name__ == "__main__":
    asyncio.run(main())

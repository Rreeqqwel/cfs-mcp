import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from cfs_mcp.archive import MAX, Policy, Section, Store, read

RAW = b'\xef\xbb\xbf{"role":"user","id":"a","text":"old"}\r\n{"type":"function_call","call_id":"c"}\n{"type":"function_call_output","call_id":"c","output":"ERROR"}\n{"role":"assistant","text":"done"}'


def node(path, *ranges):
    return dict(path=path, title=path, description="topic", ranges=list(ranges))


PLAN = [node("work"), node("work/request", [1, 1]), node("work/code", [2, 4])]


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.src = self.root / "input"
        self.src.write_bytes(RAW)
        self.store = Store(self.root, "test", self.src)
        self.stage = self.store.save(RAW, ".stage")
        self.plan = [Section(**n) for n in PLAN]

    def compact(self):
        return self.store.compact(self.stage, self.plan, Policy())["archive"]

    def test_concurrent(self):
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=4) as pool:
            keys = list(pool.map(lambda _: self.compact(), range(10)))
        self.assertEqual(len(set(keys)), 1)
        self.assertTrue(self.store.verify(keys[0])["verified"])

    def test_envelopes(self):
        import json

        for items in [
            [
                {"message": {"content": [{"type": "tool_use", "id": "u"}]}},
                {"message": {"content": [{"type": "tool_result", "tool_use_id": "u"}]}},
            ],
            [
                {"payload": {"type": "function_call", "call_id": "c"}},
                {"payload": {"type": "function_call_output", "call_id": "c"}},
            ],
            [{"tool_calls": [{"id": "a"}]}, {"tool_call_id": "a"}],
            [
                {
                    "role": "assistant",
                    "content": [{"type": "toolCall", "id": "c-001", "arguments": {}}],
                },
                {
                    "role": "toolResult",
                    "toolCallId": "c-001",
                    "content": [{"type": "text", "text": "ok"}],
                },
            ],
        ]:
            stage = self.store.save(
                b"\n".join(json.dumps(i).encode() for i in items), ".stage"
            )
            with self.assertRaises(ValueError):
                self.store.compact(
                    stage,
                    [Section(**node("one", [1, 1])), Section(**node("two", [2, 2]))],
                    Policy(),
                )

    def test_isolation(self):
        key = self.compact()
        with self.assertRaises(ValueError):
            Store(self.root, "other").load(key)
        for k in ("../secret", "/etc/passwd", "x" * 64):
            with self.assertRaises(ValueError):
                self.store.load(k)
        path = self.store.root / (key + ".cfs")
        path.write_bytes(path.read_bytes()[:-1])
        with self.assertRaises(ValueError):
            self.store.verify(key)
        with self.assertRaises(ValueError):
            self.compact()

    def test_limits(self):
        with self.src.open("wb") as f:
            f.truncate(MAX + 1)
        with self.assertRaises(ValueError):
            read(self.src, MAX)
        for policy in [Policy(root_max=1), Policy(description_max=1)]:
            with self.assertRaises(ValueError):
                self.store.compact(self.stage, self.plan, policy)

    def test_invalid(self):
        for plan in [
            [node("a", [1, 2]), node("b", [3, 4])],
            [node("a", [1, 3])],
            [node("a", [1, 5])],
            [node("a", [1, 4], [4, 4])],
            [node("../x", [1, 4])],
            [node("x/y", [1, 4])],
            [dict(node("a", [1, 4]), related=["b"])],
        ]:
            with self.assertRaises(ValueError):
                self.store.compact(self.stage, [Section(**n) for n in plan], Policy())

    def test_append(self):
        old = self.compact()
        raw = RAW + b"\n{}"
        with self.assertRaises(ValueError):
            self.store.compact(
                self.store.save(raw, ".stage"),
                [Section(**node("x", [1, 5]))],
                Policy(),
                old,
            )
        first = self.store.compact(
            self.store.save(RAW + b"\n", ".stage"), self.plan, Policy()
        )["archive"]
        new = self.store.compact(
            self.store.save(raw, ".stage"),
            [Section(**node("x", [1, 5]))],
            Policy(),
            first,
        )["archive"]
        self.assertEqual(self.store.verify(new)["records"], 5)
        self.assertEqual(self.store.load(old)[1], RAW)

    async def test_stdio(self):
        cmd = [
            "-c",
            "from cfs_mcp import main;main()",
            "--home",
            str(self.root),
            "--session",
            "test",
        ]
        params = StdioServerParameters(
            command=sys.executable, args=cmd + ["--source", str(self.src)]
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            self.assertEqual(len((await client.list_tools()).tools), 7)

            async def call(tool, **kw):
                result = await client.call_tool("cfs_" + tool, kw)
                self.assertFalse(result.isError, result.content)
                return result.structuredContent

            stage = (await call("prepare"))["stage"]
            staged = await call("mount", archive=stage, staged=True, ids=[1])
            self.assertEqual(
                staged["items"][0]["raw"].encode(), RAW.splitlines(keepends=True)[0]
            )
            key = (await call("compact", stage=stage, plan=PLAN))["archive"]
            self.assertTrue((await call("verify", archive=key))["verified"])
            self.assertEqual((await call("status", archive=key))["records"], 4)
            self.assertEqual((await call("ls", archive=key, path="work"))["total"], 2)
            self.assertEqual(
                (await call("search", archive=key, query="error"))["items"][0]["id"], 3
            )
            rows = await call(
                "mount", archive=key, paths=["work", "work/code"], ids=[1]
            )
            self.assertEqual("".join(i["raw"] for i in rows["items"]).encode(), RAW)
            self.assertEqual(
                (await call("mount", archive=key, budget=1))["next_offset"], 0
            )
            one = await call("mount", archive=key, paths=["work/request"])
            self.assertEqual(one["total"], 1)
            two = await call(
                "mount",
                archive=key,
                paths=["work/request", "work/code"],
                budget=one["estimated_used"],
            )
            self.assertEqual(two["next_offset"], 1)
            self.assertEqual(
                (await call("mount", archive=key, offset=1))["items"], rows["items"][1:]
            )
            pos = 0
            text = ""
            while pos is not None:
                part = await call(
                    "mount", archive=key, ids=[3], char_offset=pos, budget=16
                )
                pos = part["next_char"]
                text += part["items"][0]["raw"]
            self.assertEqual(text, rows["items"][2]["raw"])
        out = self.root / "out"
        subprocess.run(
            [sys.executable, *cmd, "--export", key, "--output", str(out)], check=True
        )
        self.assertEqual(out.read_bytes(), RAW)

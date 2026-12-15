import json
import os
import tempfile
import unittest

from cfs_mcp.vfs import Volume


def section(path, *pairs):
    return dict(path=path, title=path, description="navigation", ranges=pairs)


@unittest.skipUnless(os.name == "posix", "POSIX VFS")
class Mount(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.v = Volume(d.name)
        self.raw = b'\xef\xbb\xbf{"a": 1}\r\n{"b":"\\u0042"}\n{"c":3}\n'
        self.v.append(
            self.raw,
            [
                section("src"),
                section("src/a", (1, 1)),
                section("src/b", (2, 2)),
                section("src2", (3, 3)),
            ],
            12,
        )

    def active(self):
        return {
            i: s.encode() for i, s in json.loads(self.v.view.read_bytes())["loaded"]
        }

    def test_overlap(self):
        self.v.operate("mount", ["src", "src/a"], [1, 2])
        self.assertEqual(list(self.active()), [1, 2])
        self.v.operate("mount", ["src/b", "src2"])
        self.assertEqual(b"".join(self.active().values()), self.raw)
        self.v.operate("unmount", ["src/a"], [3])
        self.assertEqual(list(self.active()), [2])
        self.v.operate("clear")
        self.assertFalse(self.active())
        self.v.operate("mount", ["/"])
        self.assertEqual(b"".join(self.active().values()), self.raw)

    def test_delta(self):
        self.v.operate("mount", ids=[1])
        delta = '{"d":"🛠"}'.encode()
        self.v.append(delta, [section("src"), section("src/a", (1, 1))], 18)
        self.assertFalse(self.active())
        self.v.operate("mount", ["src/a"])
        self.assertEqual(list(self.active()), [1, 4])
        self.assertEqual(self.active()[4], delta)
        self.assertEqual(b"".join(self.v.export()), self.raw + delta)
        with self.assertRaises(ValueError):
            self.v.append(delta, [section("new", (1, 1))], 18)

    def test_atomic(self):
        before = self.v.view.read_bytes()
        for kw in [
            dict(paths=["src", "bad"]),
            dict(ids=[5]),
            dict(ids=[-1]),
            dict(ids=[True]),
        ]:
            with self.assertRaises(ValueError):
                self.v.operate("mount", **kw)
        self.assertEqual(self.v.view.read_bytes(), before)

    def test_pages(self):
        from cfs_mcp.vfs import tokens

        data = json.dumps({"tool": "日志📄" * 2500}, ensure_ascii=False).encode()
        self.v.append(data, [section("large", (1, 1))], 14)
        cursor = "0:0"
        pieces = []
        while cursor:
            cursor = self.v.operate("mount", ["large"], limit=512, cursor=cursor)[
                "next"
            ]
            part = self.active()[4]
            self.assertLessEqual(tokens(part.decode()), 512)
            pieces.append(part)
        self.assertEqual(b"".join(pieces), data)
        self.assertEqual(b"".join(Volume(self.v.home).export()), self.raw + data)
        with tempfile.TemporaryDirectory() as d:
            other = Volume(d)
            self.assertEqual(other.operate("ls"), {})
            with self.assertRaises(ValueError):
                other.operate("mount", ids=[4])

    def test_ls(self):
        self.v.append(
            b"{}\n" * 60, [section(f"file{i}", (i, i)) for i in range(1, 61)], 18
        )
        cursor = "0:0"
        rows = []
        while cursor:
            page = self.v.operate("ls", limit=128, cursor=cursor)
            cursor = page["next"]
            rows += page["entries"]
        self.assertEqual(len(rows), 63)
        self.assertEqual(len(set(map(tuple, rows))), 63)

    def test_policies(self):
        self.v.operate("mount", ids=[2], requests=2)
        self.v.operate("mount", ids=[1])
        for expected in [[2], []]:
            with Volume(self.v.home).change() as v:
                self.v.advance(v, "scoped", 1)
            self.assertEqual(list(self.active()), expected)
        self.v.operate("mount", ids=[3, 1])
        with self.v.change() as v:
            self.v.advance(v, "manual", 1)
        self.assertEqual(len(self.active()), 2)
        with self.v.change() as v:
            self.v.advance(v, "adaptive", 1)
        self.assertFalse(self.active())
        self.assertEqual(b"".join(self.v.export()), self.raw)

    def test_fifo_and_overlap(self):
        from cfs_mcp.vfs import tokens

        for i in [3, 1, 2, 3]:
            self.v.operate("mount", ids=[i])
        data = self.active()
        with self.v.change() as v:
            self.v.advance(
                v,
                "adaptive",
                sum(tokens(f"\n[{i}] " + s.decode()) for i, s in data.items()),
            )
        self.assertEqual(list(self.active()), [2, 3])

    def test_page_boundaries(self):
        payload = b'{"line":"abcdefghijk0123456789"}\n' * 100
        self.v.append(payload, [section("logs", (1, 100))], 30)
        cursor = "0:0"
        pages = 0
        while cursor:
            cursor = self.v.operate("mount", ["logs"], limit=128, cursor=cursor)["next"]
            pages += 1
            self.assertLess(pages, 200)
        self.assertGreater(pages, 1)
        self.v.operate("clear")
        self.assertEqual(list(self.v.export())[-1], payload)

    def test_many_small_records_remain_whole(self):
        item = b'{"row":"abcdefg1234567890"}\n'
        self.v.append(item * 80, [section("all", (1, 80))], 25)
        cursor = "0:0"
        while cursor:
            cursor = self.v.operate("mount", ["all"], limit=128, cursor=cursor)["next"]
        self.assertEqual(list(self.active().values()), [item] * 80)

    def test_tamper_fails_closed(self):
        meta = json.loads(self.v.view.read_bytes())
        key = meta["segments"][0][1]
        path = self.v.store.root / (key + ".cfs")
        raw = path.read_bytes()
        path.write_bytes(raw[:-1] + b"!")
        with self.assertRaises(ValueError):
            self.v.operate("mount", ["/"])
        self.assertFalse(self.active())
        with self.assertRaises(ValueError):
            list(self.v.export())

    def test_megabyte_result(self):
        data = json.dumps(dict(output="abcdefgh01234567" * 65536)).encode()
        self.v.append(data, [section("tool", (1, 1))], 42)
        nxt = self.v.operate("mount", ids=[4], limit=256)["next"]
        self.assertTrue(nxt)
        first = self.active()[4]
        self.assertTrue(data.startswith(first))
        self.v.operate("unmount", ids=[4])
        restarted = Volume(self.v.home)
        restarted.operate("mount", ids=[4], limit=256, cursor=nxt)
        self.assertTrue(data.startswith(first + self.active()[4]))
        self.assertEqual(list(restarted.export())[-1], data)

    def test_mcp_limits(self):
        import asyncio

        from cfs_mcp.vfs import server

        async def verify():
            app = server(self.v)
            schema = (await app.list_tools())[0].inputSchema["properties"]
            self.assertEqual(schema["limit"]["minimum"], 128)
            self.assertEqual(schema["limit"]["maximum"], 16384)
            self.assertEqual(schema["requests"]["maximum"], 100)
            result = await app.call_tool(
                "cfs_view", {"op": "mount", "ids": [1], "limit": 128}
            )
            self.assertEqual(json.loads(result[0].text)["loaded"], 1)

        asyncio.run(verify())

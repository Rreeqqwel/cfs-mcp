import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from hypothesis import given, settings
from hypothesis import strategies as st

from cfs_mcp.archive import Store, dump, parse, sha
from cfs_mcp.files import publish, read
from cfs_mcp.stdio import Lines
from cfs_mcp.vfs import Volume


def plan(n=1):
    return [dict(path="work", title="Docs", description="Test", ranges=[[1, n]])]


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root, "test")

    def test_quota_and_exclusive_export(self):
        with patch("cfs_mcp.archive.QUOTA", 4):
            a = self.store.save(b"{}\n", ".stage")
            self.assertEqual(self.store.save(b"{}\n", ".stage"), a)
            with self.assertRaises(ValueError):
                self.store.save(b"{}\n{}\n", ".stage")
        out = self.root / "output"
        publish(out, b"abc")
        with self.assertRaises(FileExistsError):
            publish(out, b"def")
        self.assertEqual(out.read_bytes(), b"abc")
        if os.name == "posix":
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_links(self):
        real = self.root / "real"
        real.write_bytes(b"{}")
        alias = self.root / "alias"
        alias.symlink_to(real)
        with self.assertRaises(ValueError):
            read(alias, 100)
        link = self.root / "elsewhere"
        link.symlink_to(self.store.root)
        with self.assertRaises(ValueError):
            Store(link / "child", "unrelated")
        lock = self.store.root / ".lock"
        lock.symlink_to(real)
        with self.assertRaises(ValueError):
            self.store.save(b"{}\n", ".stage")
        self.store.root.chmod(0o755)
        with self.assertRaises(ValueError):
            Store(self.root, "test")

    def test_malformed_rpc_is_private(self):
        for line in (b'{"bad":"FAKE_SENSITIVE_19"}\n', b"\xffFAKE_SENSITIVE_19\n"):
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from cfs_mcp import main;main()",
                    "--home",
                    str(self.root),
                    "--session",
                    "test",
                ],
                input=line,
                capture_output=True,
                timeout=12,
            )
            self.assertNotIn(b"FAKE_SENSITIVE_19", result.stderr + result.stdout)

    def test_invalid_metadata_under_matching_digest(self):
        raw = b"{}\n"
        for meta in [
            [],
            {},
            {
                "format": "CFS1",
                "source_sha256": sha(raw),
                "toc": {"records": 1},
                "policy": {},
                "nodes": {"x": False},
            },
        ]:
            key = self.store.save(dump(meta).encode() + b"\n" + raw, ".cfs")
            with self.assertRaises(ValueError):
                self.store.verify(key)

    def test_bad_json(self):
        for raw in [
            b"\n" * 50002,
            b"\xff",
            b"[]",
            b'{"v":NaN}',
            b'{"v":' + b"[" * 5000 + b"]" * 5000 + b"}",
        ]:
            with self.assertRaises(ValueError):
                parse(raw)

    @settings(max_examples=150, deadline=None, derandomize=True)
    @given(st.binary(max_size=2048))
    def test_malformed_bytes(self, data):
        try:
            lines, _, _ = parse(data)
        except ValueError:
            return
        self.assertEqual(b"".join(lines), data)
        for line in lines:
            self.assertIsInstance(json.loads(line.decode("utf-8-sig")), dict)

    def test_line_bound(self):
        import io

        with patch("cfs_mcp.stdio.MAX_MESSAGE", 16):
            stream = Lines(io.BytesIO(b"x" * 100))
            with self.assertRaises(StopAsyncIteration):
                asyncio.run(stream.__anext__())
            self.assertEqual(stream.stream.tell(), 17)


@unittest.skipUnless(os.name == "posix", "POSIX VFS")
class State(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.v = Volume(self.root)
        self.v.append(b"{}\n" * 24, plan(24), 1)

    def test_private_plan_error(self):
        plan_file = self.root / "plan"
        plan_file.write_text(
            '[{"path":"privateplan_FAKEKEY","description":"value_FAKEKEY"}]'
        )
        source = self.root / "delta"
        source.write_bytes(b"{}\n")
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "cfs_mcp.vfs",
                str(self.v.home),
                "--append",
                str(source),
                "--plan",
                str(plan_file),
                "--cut",
                "2",
            ],
            capture_output=True,
            timeout=15,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn(b"FAKEKEY", proc.stderr + proc.stdout)
        self.assertIn(b"title", proc.stderr)

    def test_malformed_range(self):
        state = json.loads(self.v.view.read_bytes())
        state.pop("checksum")
        state["index"]["work"] = [[1, 10**18]]
        self.v._write(state)
        with self.assertRaises(ValueError):
            self.v.operate("mount", ["/"])
        with self.assertRaises(ValueError):
            self.v.verify()

    def test_repair(self):
        self.v.operate("mount", ids=[1])
        v = json.loads(self.v.view.read_bytes())
        v["index"] = {"wrong": [[1, 2]]}
        self.v.view.write_text(dump(v))
        with self.assertRaises(ValueError):
            self.v.operate("ls")
        self.v.verify(repair=True)
        self.assertEqual(self.v.operate("ls"), {"work": [[1, 24]]})
        v = json.loads(self.v.view.read_bytes())
        v["loaded"][0][1] = "changed"
        self.v.view.write_text(dump(v))
        with self.assertRaises(ValueError):
            self.v.verify(repair=True)
        self.v.view.unlink()
        with self.assertRaises(ValueError):
            self.v.operate("mount", ids=[1])

    def test_search_pages_and_quota(self):
        lines = ('{"name":"Straße"}\n' * 140).encode()
        self.v.append(lines, plan(140), 2)
        self.v.append(lines, plan(140), 3)
        self.v.operate("mount", ids=[1])
        before = self.v.view.read_bytes()
        cursor = "0:0"
        ids = []
        while cursor:
            result = self.v.operate("search", query="STRASSE", limit=128, cursor=cursor)
            self.assertLessEqual(len(dump(result).encode()), 128)
            self.assertNotIn("Straße", dump(result))
            ids.extend(result["ids"])
            self.assertNotEqual(result["next"], cursor)
            cursor = result["next"]
        self.assertEqual(ids, list(range(25, 305)))
        with self.assertRaises(ValueError):
            self.v.operate("search", query="")
        with patch("cfs_mcp.vfs.QUOTA", 2 * len(lines) + 72):
            with self.assertRaises(ValueError):
                self.v.append(lines, plan(140), 4)
        self.assertEqual(self.v.view.read_bytes(), before)

    def test_mixed_whitespace_and_status(self):
        raw = b'{"i":1}\r \n{"i":2}\r\n' + b"{}\n" * 70
        self.v.append(raw, plan(72), 2)
        self.v.operate("mount", ["/"])
        state = json.loads(self.v.view.read_bytes())
        self.assertEqual(b"".join(s.encode() for _, s in state["loaded"][24:]), raw)
        page = self.v.operate("status", limit=2048)
        self.assertTrue(page["more_active"])
        tail = self.v.operate("status", limit=2048, cursor=page["next"])
        self.assertEqual(page["active"] + tail["active"], list(range(1, 97)))
        self.assertEqual(self.v.operate("status")["active"], list(range(1, 97)))

    def test_incomplete(self):
        self.v.append(b"{}", plan(), 2)
        with self.assertRaises(ValueError):
            self.v.append(b"{}\n", plan(), 3)
        self.assertEqual(b"".join(self.v.export()), b"{}\n" * 24 + b"{}")

    def test_concurrent(self):
        def work(i):
            v = Volume(self.root)
            v.operate("mount", ids=[i])
            self.assertIn(i, v.operate("status")["active"])
            self.assertEqual(len(b"".join(v.export())), 72)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(work, range(1, 25)))
        self.assertEqual(self.v.verify()["loaded"], 24)

    def test_invalid_args(self):
        before = self.v.view.read_bytes()
        for c in [
            "",
            ":0",
            "01:0",
            "0:-1",
            "1:0",
            "1:2:0",
            "0:99",
            "1:0\n",
            "+0:0",
            "1" * 5000 + ":0",
        ]:
            with self.assertRaises(ValueError):
                self.v.operate("mount", ids=[1], cursor=c)
        for ids in [[1, True], [1, 1.0], [False], ["1"], [0], [-1], [25]]:
            with self.assertRaises(ValueError):
                self.v.operate("mount", ids=ids)
        self.assertEqual(before, self.v.view.read_bytes())

    @settings(max_examples=45, deadline=None, derandomize=True)
    @given(
        st.lists(st.text(max_size=300), min_size=1, max_size=8), st.integers(128, 350)
    )
    def test_unicode_roundtrip(self, values, limit):
        with tempfile.TemporaryDirectory() as d:
            v = Volume(d)
            raw = b"\xef\xbb\xbf" + b"".join(
                (dump({"value": s * 8}) + "\r\n").encode() for s in values
            )
            v.append(raw, plan(len(values)), 1)
            self.assertEqual(b"".join(v.export()), raw)
            cursor = "0:0"
            recovered = b""
            while cursor:
                page = v.operate("mount", ["work"], limit=limit, cursor=cursor)
                rows = json.loads(v.view.read_bytes())["loaded"]
                self.assertLessEqual(len(dump(rows).encode()), limit)
                recovered += b"".join(s.encode() for _, s in rows)
                self.assertNotEqual(cursor, page["next"])
                cursor = page["next"]
                v.operate("clear")
            self.assertEqual(recovered, raw)

    @settings(max_examples=50, deadline=None, derandomize=True)
    @given(
        st.lists(
            st.tuples(
                st.sampled_from(["mount", "unmount", "clear"]),
                st.lists(st.integers(1, 24), min_size=1, max_size=15),
            ),
            min_size=1,
            max_size=20,
        )
    )
    def test_set_semantics(self, operations):
        expected = set()
        self.v.operate("clear")
        for op, ids in operations:
            if op == "mount":
                expected.update(ids)
            elif op == "unmount":
                expected.difference_update(ids)
            else:
                expected.clear()
            self.assertEqual(
                Volume(self.root).operate(op, ids=ids)["active"], sorted(expected)
            )

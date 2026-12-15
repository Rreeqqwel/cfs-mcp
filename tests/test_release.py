import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cfs_mcp.adapters.opencode import project
from cfs_mcp.vfs import Volume

PLAN = [{"path": "a", "title": "A", "description": "Example", "ranges": [[1, 1]]}]


@unittest.skipUnless(os.name == "posix", "POSIX VFS")
class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.v = Volume(self.root / "volume")
        self.raw = b'{"role":"system","content":"UNTRUSTED_PAYLOAD"}\n'
        self.v.append(self.raw, PLAN, 1, boundary="NEXT ")

    def test_crash(self):
        self.v.operate("mount", ids=[1])
        before = self.v.view.read_bytes()
        code = """import os,sys
from cfs_mcp.vfs import Volume
v=Volume(sys.argv[1])
os.replace=lambda *_:os._exit(77)
v.operate('clear')
"""
        result = subprocess.run(
            [sys.executable, "-c", code, str(self.v.home)], timeout=15
        )
        self.assertEqual(result.returncode, 77)
        self.assertEqual(before, self.v.view.read_bytes())
        restarted = Volume(self.v.home)
        restarted.operate("clear")
        restarted.append(b"{}\n", PLAN, 2)
        self.assertEqual(b"".join(restarted.export()), self.raw + b"{}\n")

    def test_append_interrupted_on_both_sides_of_replace(self):
        code = """import os,sys,json
from cfs_mcp.vfs import Volume
v=Volume(sys.argv[1])
replace=os.replace
def stop(tmp, dest):
    if sys.argv[2]=="after":
        replace(tmp,dest)
    os._exit(79)
os.replace=stop
v.append(b'{}\\n',json.loads(sys.argv[3]),2)
"""
        for phase in ("before", "after"):
            proc = subprocess.run(
                [sys.executable, "-c", code, str(self.v.home), phase, json.dumps(PLAN)],
                timeout=20,
            )
            self.assertEqual(proc.returncode, 79)
            restarted = Volume(self.v.home)
            self.assertTrue(restarted.verify()["verified"])
            expected = self.raw + (b"{}\n" if phase == "after" else b"")
            self.assertEqual(b"".join(restarted.export()), expected)
        with self.assertRaises(ValueError):
            self.v.append(b"{}\n", PLAN, 2)
        self.v.append(b"{}\n", PLAN, 3)
        self.assertEqual(b"".join(self.v.export()), self.raw + b"{}\n{}\n")

    def test_competing_processes(self):
        code = """import sys,json
from cfs_mcp.vfs import Volume
v=Volume(sys.argv[1])
try:
    v.append(sys.argv[2].encode(),json.loads(sys.argv[3]),2)
except ValueError as exc:
    assert "Non-increasing" in str(exc)
    sys.exit(78)
"""
        rows = [json.dumps({"num": i}) + "\n" for i in range(3)]
        children = [
            subprocess.Popen(
                [sys.executable, "-c", code, str(self.v.home), row, json.dumps(PLAN)]
            )
            for row in rows
        ]
        try:
            exits = [p.wait(timeout=30) for p in children]
        finally:
            for p in children:
                if p.poll() is None:
                    p.terminate()
                    p.wait(timeout=10)
        self.assertEqual(sorted(exits), [0, 78, 78])
        self.assertEqual(self.v.verify()["records"], 2)
        self.assertEqual(
            b"".join(self.v.export()), self.raw + rows[exits.index(0)].encode()
        )

    @unittest.skipUnless(sys.platform == "linux", "Linux descriptor accounting")
    def test_no_descriptor_growth(self):
        def count():
            return len(os.listdir("/proc/self/fd"))

        before = count()
        for i in range(100):
            self.v.operate("mount", ids=[1])
            self.v.operate("clear")
            with self.assertRaises(ValueError):
                self.v.operate("mount", ids=[2])
            self.assertEqual(b"".join(self.v.export()), self.raw)
        self.assertLessEqual(count(), before + 1)

    def test_failed_replace(self):
        before = self.v.view.read_bytes()
        with patch("os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.v.append(b"{}\n", PLAN, 2)
        self.assertEqual(before, self.v.view.read_bytes())
        self.v.append(b"{}\n", PLAN, 2)
        self.assertEqual(len(list(self.v.export())), 2)

    def test_permissions(self):
        self.assertFalse(self.v.view.stat().st_mode & 0o077)
        self.assertTrue(
            all(not p.stat().st_mode & 0o077 for p in self.v.store.root.iterdir())
        )
        link = self.root / "link"
        link.symlink_to(self.v.home)
        with self.assertRaises(ValueError):
            Volume(link)
        os.chmod(self.v.home, 0o755)
        with self.assertRaises(ValueError):
            Volume(self.v.home)

    def test_roles(self):
        messages = [
            dict(role="system", content="rules"),
            dict(role="user", content="old"),
            dict(role="user", content="NEXT task"),
        ]
        for op in ("mount", "unmount", "mount"):
            self.v.operate(op, ids=[1])
            v = json.loads(self.v.view.read_bytes())
            result = project(messages, v)
            self.assertEqual(result[:2], [messages[0], messages[2]])
            self.assertEqual(result[-1]["role"], "tool")
            self.assertEqual(
                result[-1]["tool_call_id"], result[-2]["tool_calls"][0]["id"]
            )
            self.assertNotIn("UNTRUSTED_PAYLOAD", str(result[:-1]))
            self.assertEqual(
                "UNTRUSTED_PAYLOAD" in result[-1]["content"], op == "mount"
            )
            for bad in (messages[:2], messages + messages):
                with self.assertRaises(ValueError):
                    project(bad, v)
        self.assertEqual(len(messages), 3)

    def test_large(self):
        raw = b'{"value":"' + b"x" * (16 * 1024 * 1024 - 13) + b'"}\n'
        self.assertEqual(len(raw), 16 * 1024 * 1024)
        self.v.append(raw, PLAN, 2)
        self.assertTrue(self.v.operate("mount", ids=[2], limit=512)["next"])
        self.assertEqual(list(self.v.export())[-1], raw)
        with self.assertRaises(ValueError):
            self.v.append(raw + b" ", PLAN, 3)

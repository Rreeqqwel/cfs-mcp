import json
import os
import tempfile
import unittest
from pathlib import Path

from cfs_mcp.adapters.checkpoint import extract
from cfs_mcp.archive import dump
from cfs_mcp.vfs import Volume


@unittest.skipUnless(os.name == "posix", "POSIX checkpoint")
class Checkpoint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.h = Path(tmp.name)
        self.v = Volume(self.h / "v")
        self.src = self.h / "session"

    def test_omp(self):
        events = [
            dict(type="session", id="first"),
            dict(
                type="message", message=dict(role="user", content="hello", timestamp=1)
            ),
            dict(
                type="message",
                message=dict(
                    role="assistant",
                    content=[
                        dict(type="thinking", thinking="hidden"),
                        dict(type="text", text="visible", signature="hidden"),
                    ],
                    timestamp=2,
                    stopReason="stop",
                ),
            ),
        ]

        def get():
            self.src.write_bytes(("\n".join(map(dump, events)) + "\n").encode())
            return extract(self.v, self.src, "omp")

        raw, plan, cut, base = get()
        self.assertIn(b"visible", raw)
        self.assertNotIn(b"hidden", raw)
        self.v.append(raw, plan, cut, expected_count=base)
        with self.assertRaises(ValueError):
            get()
        events += [
            dict(
                type="message", message=dict(role="user", content="next", timestamp=3)
            ),
            dict(
                type="message",
                message=dict(
                    role="assistant", content="done", timestamp=4, stopReason="stop"
                ),
            ),
        ]
        delta, plan, cut, base = get()
        self.assertNotIn(b"visible", delta)
        self.assertEqual(base, 2)
        events[0]["id"] = "other"
        with self.assertRaises(ValueError):
            get()
        self.v.append(delta, plan, cut, expected_count=base)
        self.assertEqual(b"".join(self.v.export()), raw + delta)
        with self.assertRaises(ValueError):
            self.v.append(delta, plan, cut + 1, expected_count=base)

    def test_opencode_23_tool_content(self):
        state = dict(
            status="completed",
            input={"op": "mount", "ids": [1]},
            content=[
                dict(type="text", text="first receipt"),
                dict(type="file", url="private attachment"),
                dict(type="text", text="second receipt"),
            ],
            metadata={"hidden": "private"},
        )
        messages = [
            dict(type="user", text="question"),
            dict(
                type="assistant",
                content=[
                    dict(type="tool", id="call1", name="archive_cfs_view", state=state)
                ],
                finish="tool-calls",
            ),
            dict(
                type="assistant",
                content=[dict(type="text", text="done")],
                finish="stop",
            ),
        ]

        def get():
            self.src.write_bytes(
                dump(dict(info=dict(id="demo"), messages=messages)).encode()
            )
            return extract(self.v, self.src, "opencode")

        raw, plan, cut, base = get()
        self.assertIn(b"first receipt", raw)
        self.assertIn(b"second receipt", raw)
        self.assertNotIn(b"private", raw)
        del state["content"]
        with self.assertRaises(ValueError):
            get()

    def test_opencode_length_continuation(self):
        def answer(text, reason):
            return dict(
                type="assistant", content=[dict(type="text", text=text)], finish=reason
            )

        messages = [
            dict(type="user", text="first"),
            answer("start", "length"),
            dict(type="synthetic", text="please continue ↩", time=99),
            answer("end", "stop"),
            dict(type="idle"),
        ]

        def extract_now():
            self.src.write_bytes(
                dump(dict(info=dict(id="demo"), messages=messages)).encode()
            )
            return extract(self.v, self.src, "opencode")

        raw, plan, cut, base = extract_now()
        self.assertEqual(len(plan), 2)
        self.assertEqual(plan[1]["ranges"], [[1, 4]])
        entry = json.loads(raw.splitlines()[2])
        self.assertEqual(entry["role"], "synthetic")
        self.assertEqual(
            entry["content"], [dict(type="text", text="please continue ↩")]
        )
        self.v.append(raw, plan, cut, boundary="NEXT ", expected_count=base)
        messages.extend([dict(type="user", text="NEXT more"), answer("done", "stop")])
        delta, plan, cut, base = extract_now()
        self.assertEqual(base, 4)
        self.assertNotIn(b"continue", delta)
        self.v.append(delta, plan, cut, boundary="END ", expected_count=base)
        self.assertEqual(b"".join(self.v.export()), raw + delta)
        messages[2].pop("text")
        with self.assertRaises(ValueError):
            extract_now()

    def test_opencode_empty_completed_response(self):
        message = dict(type="assistant", content=[], finish="stop")

        def export():
            self.src.write_bytes(
                dump(
                    dict(
                        info=dict(id="demo"),
                        messages=[
                            dict(type="user", text="first"),
                            message,
                            dict(type="idle"),
                        ],
                    )
                ).encode()
            )
            return extract(self.v, self.src, "opencode")

        raw, plan, cut, base = export()
        self.assertEqual(json.loads(raw.splitlines()[1])["content"], [])
        for result in [
            dict(content=[], finish="length"),
            dict(content=[], finish="error"),
            dict(content=[dict(type="reasoning", text="hidden")], finish="stop"),
            dict(content=[dict(type="file", url="private")], finish="stop"),
        ]:
            message.update(result)
            with self.assertRaises(ValueError):
                export()
        message.pop("content")
        with self.assertRaises(ValueError):
            export()

    def test_opencode(self):
        messages = [
            dict(type="user", text="hello", files=["attachment"]),
            dict(
                type="assistant",
                content=[
                    dict(type="reasoning", text="hidden"),
                    dict(type="text", text="visible"),
                ],
                finish="stop",
            ),
            dict(type="idle"),
        ]

        def get():
            self.src.write_bytes(
                dump(dict(info=dict(id="demo"), messages=messages)).encode()
            )
            return extract(self.v, self.src, "opencode")

        raw, plan, cut, base = get()
        self.assertNotIn(b"hidden", raw)
        self.assertNotIn(b"attachment", raw)
        self.assertEqual(cut, 2)
        messages[1]["finish"] = "tool-calls"
        with self.assertRaises(ValueError):
            get()

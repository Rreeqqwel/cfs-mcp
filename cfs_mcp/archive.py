"""CFS1 content-addressed snapshots."""

import hashlib
import json
import re

from pydantic import BaseModel, ConfigDict, Field, StrictInt
from pydantic_core import from_json

from .files import check, locked, private, publish, read

MB = 1024**2
QUOTA = 512 * MB
MAX_FILES = 10000
MAX = 16 * MB


def sha(b):
    return hashlib.sha256(b).hexdigest()


def dump(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def estimate(s):
    return (len(s.encode()) + 3) // 4


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    path: str = Field(min_length=1, max_length=512)
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=8192)
    ranges: list[tuple[StrictInt, StrictInt]] = Field(default_factory=list)
    related: list[str] = Field(default_factory=list, max_length=32)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    leaf_target: int = Field(default=3500, gt=0)
    description_max: int = Field(default=300, gt=0)
    root_max: int = Field(default=1600, gt=0, le=32000)


def decode(data):
    # Bound expansion even on Python builds that allow very deep JSON.
    check(
        sum(data.count(c) for c in (b"{", b"[", b",")) <= 1000000,
        "JSON structure too large",
    )
    return from_json(data, allow_inf_nan=False, cache_strings=False)


def records(raw):
    """Split only on LF. A lone CR is legal JSON whitespace."""
    check(
        0 < len(raw) <= MAX and raw.count(b"\n") <= 50000,
        "Invalid JSONL size or line count",
    )
    lines = raw.split(b"\n")
    for j in range(len(lines) - 1):
        lines[j] += b"\n"
    if not lines[-1]:
        lines.pop()
    check(0 < len(lines) <= 50000, "Expected 1..50000 JSONL records")
    return lines


def parse(raw):
    lines = records(raw)
    index = []
    groups = {}
    for i, data in enumerate(lines, 1):
        line = data.removesuffix(b"\n")
        try:
            obj = decode(line.removeprefix(b"\xef\xbb\xbf"))
        except (ValueError, RecursionError):
            raise ValueError(f"Invalid UTF-8 JSON on line {i}") from None
        check(isinstance(obj, dict), "Expected JSON objects")
        p = obj.get("payload", obj.get("message", obj))
        if not isinstance(p, dict):
            p = obj
        refs = []
        for block in [obj, p] + (
            p["content"] if isinstance(p.get("content"), list) else []
        ):
            if not isinstance(block, dict):
                continue
            ref = (
                block.get("call_id")
                or block.get("tool_call_id")
                or block.get("toolCallId")
                or block.get("tool_use_id")
            )
            if block.get("type") in (
                "tool_use",
                "function_call",
                "custom_tool_call",
                "toolCall",
            ):
                ref = ref or block.get("id")
            if isinstance(ref, str):
                refs.append(ref)
            calls = block.get("tool_calls")
            if isinstance(calls, list):
                refs.extend(
                    c["id"]
                    for c in calls
                    if isinstance(c, dict) and isinstance(c.get("id"), str)
                )
        check(len(set(refs)) <= 128, "Too many calls per record")
        for ref in set(refs):
            check(len(ref) <= 256, "Long call id")
            groups.setdefault(ref, []).append(i)
        check(
            estimate(dump(sorted(set(refs)))) <= 30000,
            "Call index exceeds page capacity",
        )
        check(len(groups) <= 100000, "Too many call IDs")
        preview = line[:480].decode(errors="ignore")
        index.append(
            dict(
                id=i,
                role=str(p.get("role", p.get("type", "unknown")))[:64]
                .encode(errors="replace")
                .decode(),
                calls=sorted(set(refs)),
                bytes=len(data),
                sha256=sha(data),
                preview=preview[:120],
                more=len(preview) > 120,
            )
        )
    return lines, index, groups


def build(raw, plan, policy, parent):
    lines, _, groups = parse(raw)
    nodes = {}
    owners = {}
    check(0 < len(plan) <= 2000, "Need 1..2000 sections")
    for s in plan:
        path = s.path
        check(
            path not in nodes
            and all(
                re.fullmatch(r"[\w. -]+", x) and x.strip(" .") for x in path.split("/")
            ),
            "Invalid or duplicate path",
        )
        check(
            estimate(s.description) <= policy.description_max, "Description too large"
        )
        nodes[path] = dict(
            id=sha(path.encode()), **s.model_dump(mode="json"), children=[]
        )
    total = 0
    for path, n in nodes.items():
        if "/" in path:
            up = path.rsplit("/", 1)[0]
            check(
                up in nodes, "Missing parent directory. List each ancestor in the plan."
            )
            nodes[up]["children"].append(path)
        check(
            all(r in nodes and r != path for r in n["related"]), "Invalid related path"
        )
        for a, b in n["ranges"]:
            check(1 <= a <= b <= len(lines), "Invalid range")
            total += (b - a + 1) * (path.count("/") + 1)
            check(total <= 500000, "Too many nested references")
            for i in range(a, b + 1):
                check(i not in owners, "Duplicate record")
                owners[i] = path
    check(len(owners) == len(lines), "Incomplete coverage")
    for ids in groups.values():
        check(
            len({owners[i] for i in ids}) == 1,
            "Keep linked calls together " + str(ids[:10]),
        )
    ids_by_path = {}
    hashed = 0
    for path in sorted(nodes, key=lambda x: -x.count("/")):
        n = nodes[path]
        check(bool(n["children"]) != bool(n["ranges"]), "Only leaves must own records")
        ids = sorted(
            [i for a, b in n["ranges"] for i in range(a, b + 1)]
            + [i for c in n["children"] for i in ids_by_path.pop(c)]
        )
        ids_by_path[path] = ids
        h = hashlib.sha256()
        for i in ids:
            hashed += len(lines[i - 1])
            check(hashed <= 256 * MB, "Split a large deeply nested tree")
            h.update(lines[i - 1])
        size = sum(len(lines[i - 1]) for i in ids)
        n.update(
            bytes=size,
            estimated_tokens=(size + 3) // 4,
            sha256=h.hexdigest(),
            records=len(ids),
        )
    roots = [summary(n) for path, n in nodes.items() if "/" not in path]
    toc = dict(roots=roots, records=len(lines), parent=parent)
    check(
        estimate(dump(dict(toc, archive="0" * 64))) <= policy.root_max,
        "Root budget exceeded",
    )
    return dict(
        format="CFS1",
        policy=policy.model_dump(),
        toc=toc,
        nodes=nodes,
        source_sha256=sha(raw),
    )


def summary(n):
    return {
        k: n[k] for k in ("path", "title", "description", "estimated_tokens", "records")
    }


class Store:
    def __init__(self, home, session, source=None):
        check(
            isinstance(session, str)
            and bool(re.fullmatch("[a-zA-Z0-9_-]{1,80}", session)),
            "Use a session name of 1..80 ASCII letters, digits, underscores or hyphens",
        )
        self.root = private(private(home) / sha(session.encode()))
        self.source = source

    def save(self, data, suffix):
        check(suffix in (".stage", ".cfs", ".link"), "Invalid object type")
        check(
            0 < len(data) <= MAX + (4 * MB if suffix == ".cfs" else 0),
            "Invalid object size",
        )
        key = sha(data)
        dest = self.root / (key + suffix)
        with locked(self.root / ".lock"):
            if not dest.exists():
                size = len(data)
                for i, path in enumerate(self.root.iterdir(), 1):
                    size += path.lstat().st_size
                    check(
                        i < MAX_FILES and size <= QUOTA,
                        "Session quota reached. Back up and rotate the session.",
                    )
            publish(dest, data, deduplicate=True)
        return key

    def get(self, key, suffix):
        check(suffix in (".stage", ".cfs", ".link"), "Invalid object type")
        check(
            isinstance(key, str) and bool(re.fullmatch("[0-9a-f]{64}", key)),
            "Invalid id",
        )
        data = read(
            self.root / (key + suffix),
            MAX if suffix == ".stage" else MAX + 4 * MB,
            internal=True,
        )
        check(sha(data) == key, "Checksum mismatch")
        return data

    def load(self, key):
        head, raw = self.get(key, ".cfs").split(b"\n", 1)
        check(len(head) < 4 * MB and len(raw) <= MAX, "Size limit")
        m = decode(head)
        check(
            isinstance(m, dict)
            and m.get("format") == "CFS1"
            and sha(raw) == m.get("source_sha256")
            and isinstance(m.get("nodes"), dict)
            and 0 < len(m["nodes"]) <= 2000
            and isinstance(m.get("policy"), dict)
            and isinstance(m.get("toc"), dict)
            and type(m["toc"].get("records")) is int
            and 1 <= m["toc"]["records"] <= 50000
            and m["toc"]["records"] == raw.count(b"\n") + int(not raw.endswith(b"\n"))
            and raw,
            "Invalid archive",
        )
        return m, raw

    def compact(self, stage, plan, policy, parent=None):
        raw = self.get(stage, ".stage")
        return self.seal(raw, plan, policy, parent)

    def seal(self, raw, plan, policy, parent=None):
        if parent is not None:
            old = self.load(parent)[1]
            check(
                raw.startswith(old) and (len(raw) == len(old) or old.endswith(b"\n")),
                "Expected cumulative transcript with complete parent lines",
            )
        m = build(raw, plan, policy, parent)
        head = dump(m).encode()
        check(len(head) < 4 * MB, "Metadata too large")
        decode(head)
        check(
            all(estimate(dump(n)) <= 32000 for n in m["nodes"].values()),
            "Node exceeds page capacity. Split ranges into subtrees",
        )
        return dict(m["toc"], archive=self.save(head + b"\n" + raw, ".cfs"))

    def verify(self, key):
        try:
            return self._verify(key)
        except (TypeError, KeyError, AttributeError, IndexError):
            raise ValueError("Invalid archive metadata") from None

    def _verify(self, key):
        m, raw = self.load(key)
        plan = [
            Section.model_validate_json(dump({k: n[k] for k in Section.model_fields}))
            for n in m["nodes"].values()
        ]
        parent = m["toc"]["parent"]
        if parent is not None:
            old = self.load(parent)[1]
            check(
                raw.startswith(old) and (len(raw) == len(old) or old.endswith(b"\n")),
                "Parent mismatch",
            )
        check(build(raw, plan, Policy(**m["policy"]), parent) == m, "Invalid metadata")
        return dict(
            verified=True,
            source_sha256=sha(raw),
            bytes=len(raw),
            records=m["toc"]["records"],
        )

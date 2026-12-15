"""Stage only reviewed files or inspect a clean uv build. Never uploads."""

import argparse
import hashlib
import json
import re
import tarfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.3.0a2"
TAG = "0.3.0-alpha.2"
CODE = """cfs_mcp/__init__.py cfs_mcp/archive.py cfs_mcp/files.py cfs_mcp/stdio.py cfs_mcp/vfs.py
cfs_mcp/adapters/omp.ts cfs_mcp/adapters/opencode.py cfs_mcp/adapters/bridge.py cfs_mcp/adapters/checkpoint.py""".split()
DOCS = """README.md LICENSE SECURITY.md CHANGELOG.md pyproject.toml docs/format.md docs/tools.md docs/release.md
docs/adapters.md docs/integration.md docs/results.md docs/research.md docs/release-notes.md docs/demo.gif""".split()
EXTRA = """.gitattributes uv.lock server.json .github/workflows/test.yml .gitignore scripts/measure.py scripts/wire.py
scripts/hosts.py scripts/omp_probe.py scripts/release.py scripts/smoke.py
tests/omp.mjs tests/test_server.py tests/test_vfs.py tests/test_release.py tests/test_hardening.py
tests/test_gateway.py tests/test_checkpoint.py""".split()


def require(value, error):
    if not value:
        raise SystemExit(error)


def audit(name, data):
    if name.endswith(".gif"):
        require(data.startswith(b"GIF8"), "Invalid terminal recording")
        return
    body = data.decode("utf-8")
    pattern = r"(/home/[a-zA-Z0-9._-]+/|/Users/[a-zA-Z0-9._-]+/|[A-Z]:\\Users\\|sk-[\w-]{25,}|gh[pousr]_[\w]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[A-Z0-9]{16})"
    require(not re.search(pattern, body), f"Review sensitive content in {name}")


def stage(dest, owner):
    require(not dest.exists(), "Choose a new directory")
    if owner:
        require(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?", owner)
            and owner.lower() != "owner",
            "Supply an authenticated GitHub username",
        )
    for name in CODE + DOCS + EXTRA:
        src = ROOT / name
        require(src.resolve() == src, "Unexpected symlink")
        data = src.read_bytes()
        if owner and name == "pyproject.toml":
            data += f'\n[project.urls]\nRepository = "https://github.com/{owner}/CFS-MCP"\n'.encode()
        if owner and name == "server.json":
            data = data.replace(b"io.github.OWNER/", f"io.github.{owner}/".encode())
        if owner and name == "README.md":
            require(b"mcp-name:" not in data, "README already bound")
            # PyPI does not resolve repository-relative README links.
            base = f"https://github.com/{owner}/CFS-MCP/blob/v{TAG}/"
            image = f"https://raw.githubusercontent.com/{owner}/CFS-MCP/v{TAG}/docs/demo.gif"
            text = data.decode().replace("](docs/demo.gif)", f"]({image})")
            data = re.sub(
                r"\]\(((?:docs|scripts)/[^)]+|LICENSE|SECURITY.md|CHANGELOG.md)\)",
                lambda m: "](" + base + m[1] + ")",
                text,
            ).encode()
            data += f"\n<!-- mcp-name: io.github.{owner}/cfs-mcp -->\n".encode()
        if owner and name == "docs/release-notes.md":
            # The GitHub release body is rendered outside the docs directory.
            base = f"https://github.com/{owner}/CFS-MCP/blob/v{TAG}/"
            data = re.sub(
                r"\]\(((?:\.\./)?[a-zA-Z-]+\.md)\)",
                lambda m: (
                    "]("
                    + base
                    + (Path("docs") / m[1]).as_posix().replace("docs/../", "")
                    + ")"
                ),
                data.decode(),
            ).encode()
        audit(name, data)
        out = dest / name
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
    validate(dest)
    print("Staged", len(CODE + DOCS + EXTRA), "files", dest)


def validate(root):
    server = json.loads((root / "server.json").read_bytes())
    pkg = server["packages"][0]
    meta = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    require(
        server["version"] == TAG
        and meta["version"] == pkg["version"] == VERSION
        and meta["name"] == pkg["identifier"] == "cfs-mcp",
        "Version mismatch",
    )
    if server["name"] != "io.github.OWNER/cfs-mcp":
        require(
            "mcp-name: " + server["name"]
            in (root / "README.md").read_text(encoding="utf-8"),
            "Missing ownership marker",
        )
    return server


def inspect(directory):
    validate(ROOT)
    base = "cfs_mcp-" + VERSION
    wheel = directory / (base + "-py3-none-any.whl")
    source = directory / (base + ".tar.gz")
    with zipfile.ZipFile(wheel) as z:
        prefix = base + ".dist-info/"
        names = CODE + [
            prefix + x
            for x in [
                "METADATA",
                "WHEEL",
                "entry_points.txt",
                "licenses/LICENSE",
                "RECORD",
            ]
        ]
        require(sorted(z.namelist()) == sorted(names), "Unexpected wheel members")
        for name in z.namelist():
            data = z.read(name)
            audit(name, data)
            if name in CODE:
                require(data == (ROOT / name).read_bytes(), f"Wheel mismatch {name}")
        require(
            (ROOT / "README.md").read_bytes().strip() in z.read(prefix + "METADATA"),
            "Missing README",
        )
    with tarfile.open(source) as t:
        require(
            sorted(t.getnames())
            == sorted(
                base + "/" + x
                for x in CODE
                + DOCS
                + [
                    "PKG-INFO",
                    ".gitignore",
                    "uv.lock",
                    "scripts/smoke.py",
                    "scripts/measure.py",
                ]
            ),
            "Unexpected sdist members",
        )
        for member in t:
            require(member.isfile(), "Unexpected link in sdist")
            name = member.name.split("/", 1)[1]
            data = t.extractfile(member).read()
            audit(name, data)
            if name != "PKG-INFO":
                require(data == (ROOT / name).read_bytes(), f"sdist mismatch {name}")
    (directory / "SHA256SUMS").write_bytes(
        "".join(
            hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
            for p in (wheel, source)
        ).encode()
    )
    print("Wheel and sdist match the release allowlist. SHA256SUMS written.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--stage", type=Path)
    group.add_argument("--check", type=Path)
    parser.add_argument("--owner")
    args = parser.parse_args()
    if args.stage:
        stage(args.stage, args.owner)
    else:
        require(not args.owner, "Apply --owner during staging")
        inspect(args.check)

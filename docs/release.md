# Release procedure

Python uses `0.3.0a2`. The Git tag is `v0.3.0-alpha.2`. The registry server uses `0.3.0-alpha.2` and its PyPI package uses `0.3.0a2`. Alpha 1 already existed as a local build. Its artifacts must remain distinguishable. Never reuse an uploaded version.

## Prepare a clean public tree

The checkout can contain private research. **Never push the research checkout or run a blanket upload from its dist directory.** Only use a fresh staged directory. The checked-in `server.json` is a template. A neutral build is for testing. The [registry checks the package README for a matching ownership marker](https://modelcontextprotocol.io/registry/package-types). Bind the verified owner before the final build. An owner-bound build has different hashes.

Use Python 3.11+, uv, Node 24+, Git and GitHub CLI. Check the authenticated account and availability of both the intended GitHub repository and the PyPI project name. Use an account authorized for the exact namespace. The commands below assume an individual GitHub namespace, the repository name CFS-MCP and a new repository. For an existing repository, work in a separate clean clone and review its history before publishing.

```sh
set -eu
OWNER="$(gh api user --jq .login)"
test -n "$OWNER"
OUT="$(mktemp -d)/CFS-MCP"
python3 scripts/release.py --stage "$OUT" --owner "$OWNER"
cd "$OUT"
uv sync --locked
uv run --locked ruff check cfs_mcp scripts tests
uv run --locked python -m unittest discover -s tests
node tests/omp.mjs
uv build
uv run --locked python scripts/release.py --check dist
uvx twine check dist/*.whl dist/*.tar.gz
(cd dist && sha256sum -c SHA256SUMS)
uv venv .smoke
uv pip install --python .smoke/bin/python dist/*.whl
.smoke/bin/python -I scripts/smoke.py
uvx --from ./dist/cfs_mcp-0.3.0a2-py3-none-any.whl cfs-mcp --help
```

Validate the template against its linked schema. Review the README marker, wheel METADATA, manifest, links and git staging area. Do not include smoke environments or test outputs. The following validation downloads the official schema only.

```sh
uv run --locked python - <<'PY'
import json, jsonschema, pathlib, urllib.request
doc = json.loads(pathlib.Path("server.json").read_bytes())
with urllib.request.urlopen(doc["$schema"], timeout=20) as r:
    jsonschema.validate(doc, json.load(r))
assert "OWNER" not in doc["name"]
PY
```

If the four clients are installed on Linux, also run `.smoke/bin/python -I scripts/wire.py` and `.smoke/bin/python -I scripts/hosts.py`. Both use disposable sessions. The optional OMP live probe incurs provider usage and is separate from CI. Review the limitations in [results](results.md). Run remote CI on the intended platforms before expanding compatibility claims.

## Publication by the owner only

The following operations create public records. Stop on any unexpected identity, name conflict or failed check. Use authenticated tooling or trusted publishing. Never paste secrets into commands, files or logs.

```sh
git init -b main
git add .github .gitattributes .gitignore cfs_mcp docs scripts tests LICENSE README.md SECURITY.md CHANGELOG.md pyproject.toml uv.lock server.json
git diff --cached --stat
git diff --cached --check
git commit -m "Release CFS MCP 0.3.0 Alpha 2"
git tag -a v0.3.0-alpha.2 -m "CFS MCP 0.3.0 Alpha 2"
gh repo create "$OWNER/CFS-MCP" --public --source=. --remote=origin
git push -u origin main
git push origin v0.3.0-alpha.2
```

Check the remote CI results and the exact tree. After the approved checks pass, publish the two archives to PyPI. Wait for index propagation and check the installed version and description before registering. Use [uv publishing](https://docs.astral.sh/uv/guides/package/) and the [official mcp-publisher CLI](https://modelcontextprotocol.io/registry/quickstart).

```sh
uv publish dist/*.whl dist/*.tar.gz
uvx --refresh --from 'cfs-mcp==0.3.0a2' cfs-mcp --help
mcp-publisher login github
mcp-publisher publish
gh release create v0.3.0-alpha.2 dist/*.whl dist/*.tar.gz dist/SHA256SUMS --verify-tag --prerelease --title "CFS MCP 0.3.0 Alpha 2" --notes-file docs/release-notes.md
```

Check the registry for the exact server name and version. If registration fails after PyPI publication, fix registry-only metadata without replacing the package. Changes to package metadata or code require a new version, a rebuilt package and a fresh review. For a critical regression, stop recommending the build, communicate the issue privately to affected operators where possible, and consider yanking the affected version. Restore complete backed-up volumes when rolling clients back.

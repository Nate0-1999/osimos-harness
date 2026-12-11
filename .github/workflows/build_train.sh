#!/usr/bin/env bash
# From a clean pair of sibling checkouts named harness and spine, using Python 3.12.
set -euo pipefail
export VERSION=${1:?supply the cut version}
[[ "$VERSION" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]
root=$PWD
for project in spine harness; do
  [[ ! -e "$project/dist" ]] || { echo "Use a fresh checkout: $project/dist exists" >&2; exit 1; }
done
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
python - <<'PY'
import json
import os
import re
import runpy
import tomllib
from pathlib import Path

version = os.environ["VERSION"]

def replace_once(path, pattern, replacement):
    text, count = re.subn(pattern, replacement, path.read_text(), flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f"{path}: expected one version field, found {count}")
    path.write_text(text)

def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate OpenAPI or fingerprint history field")
    return fields

path = Path("harness/pyproject.toml")
pin, = [dep for dep in tomllib.loads(path.read_text())["project"]["optional-dependencies"]["memory"] if dep.startswith("osimos-memory==")]
if not re.fullmatch(r"osimos-memory==[0-9]+\.[0-9]+\.[0-9]+", pin):
    raise ValueError(f"expected an unqualified osimos-memory==X.Y.Z dependency, found {pin!r}")
for project in ("spine", "harness"):
    replace_once(Path(project, "src", project, "__init__.py"), r'^__version__ = "[0-9.]+"$', f'__version__ = "{version}"')
replace_once(path, r"""(["'])""" + re.escape(pin) + r"\1", f'"osimos-memory=={version}"')

path = Path("spine/openapi.json")
doc = json.loads(path.read_text(), object_pairs_hook=unique)
if not isinstance(doc["info"]["version"], str):
    raise ValueError("expected one OpenAPI info.version string")
doc["info"]["version"] = version
contract = runpy.run_path("spine/src/spine/api_contract.py")
history = json.loads(Path("spine/api_contract_fingerprints.json").read_text(), object_pairs_hook=unique)
digest = contract["require_known_contract_fingerprint"](doc, history)
path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
print(f"Stamped both packages, dependency and OpenAPI {version}; API contract {contract['API_CONTRACT_VERSION']} {digest}")
PY

diff -ru --exclude=__pycache__ --exclude=__init__.py spine/src/spine/_shared harness/src/harness/_shared
python -m pip install build twine
for project in spine harness; do
  (cd "$project" && python -m build --sdist --wheel)
  if [[ $project == harness ]]; then python harness/scripts/verify_sdist.py harness/dist/*.tar.gz; fi
  python -m pip wheel --no-deps --wheel-dir "$tmp/$project" "$project"/dist/*.tar.gz
  cmp "$project"/dist/*.whl "$tmp/$project"/*.whl
  python -m twine check "$project"/dist/*
done
python -m venv "$tmp/smoke"
"$tmp/smoke/bin/python" -m pip install --find-links "$tmp/spine" "$tmp/harness"/osimos_harness-*.whl
"$tmp/smoke/bin/osimos" --help > /dev/null
(cd "$tmp" && "$tmp/smoke/bin/python" "$root/harness/scripts/verify_wheel.py" --standalone)
"$tmp/smoke/bin/python" -m pip install --find-links "$tmp/spine" --find-links "$tmp/harness" "osimos-harness[memory]==$VERSION"
for project in spine harness; do
  (cd "$tmp" && "$tmp/smoke/bin/python" "$root/$project/scripts/verify_wheel.py")
done
if ! command -v uv > /dev/null; then python -m pip install uv; fi
export UV_TOOL_DIR="$tmp/uv-tools" UV_TOOL_BIN_DIR="$tmp/uv-bin" UV_PYTHON_DOWNLOADS=never
python -c 'import sys; from pathlib import Path; print("osimos-memory @", Path(sys.argv[1]).as_uri())' \
  "$tmp/spine"/osimos_memory-*.whl > "$tmp/memory-constraint.txt"
uv tool install --python "$(python -c 'import sys; print(sys.executable)')" \
  --constraints "$tmp/memory-constraint.txt" "$tmp/harness/osimos_harness-$VERSION-py3-none-any.whl[memory]"
"$UV_TOOL_BIN_DIR/osimos" --help > /dev/null
(cd "$tmp" && "$UV_TOOL_DIR/osimos-harness/bin/python" "$root/harness/scripts/verify_wheel.py")
echo "uv tool installed-wheel smoke passed"
shasum -a 256 {harness,spine}/dist/* > SHA256SUMS
cat SHA256SUMS

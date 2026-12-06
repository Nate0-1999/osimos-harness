"""Verify an installed osimos-harness wheel from outside its source checkout."""

from __future__ import annotations

import re
import sys
from importlib import resources
from importlib.metadata import distribution, version
from importlib.util import find_spec

from fastapi.testclient import TestClient

from harness import __version__
from harness.daemon import create_app


def main() -> None:
    """Prove metadata, command wiring, bundled assets, and clone-free serving."""

    package = distribution("osimos-harness")
    assert version("osimos-harness") == __version__
    assert any(
        dep.startswith(f"osimos-memory=={__version__};") and "memory" in dep.split(";")[1]
        for dep in package.requires or []
    )
    if "--standalone" in sys.argv:
        assert find_spec("spine") is None
        from importlib.metadata import PackageNotFoundError

        try:
            distribution("osimos-memory")
        except PackageNotFoundError:
            pass
        else:
            raise AssertionError("Standalone install pulled in Memory")
    else:
        assert version("osimos-memory") == __version__
    assert any(
        entry.name == "osimos" and entry.value == "harness.cli:main"
        for entry in package.entry_points
        if entry.group == "console_scripts"
    )

    web_root = resources.files("harness").joinpath("_web")
    index = web_root.joinpath("index.html").read_text(encoding="utf-8")
    references = re.findall(r'(?:src|href)="/([^"?#]+)', index)
    assert references
    assert all(web_root.joinpath(reference).is_file() for reference in references)
    assert resources.files("harness").joinpath("resources", "docker-compose.yml").is_file()

    installed_names = {str(path) for path in package.files or ()}
    assert not any("node_modules" in path for path in installed_names)
    assert not any("garden/" in path.lower() for path in installed_names)
    assert not any(path.startswith("web/src/") for path in installed_names)

    with resources.as_file(web_root) as web_directory:
        with TestClient(create_app(web_directory)) as client:
            response = client.get("/")
    assert response.status_code == 200
    assert "OSIMOS" in response.text

    print("osimos-harness installed-wheel smoke passed")


if __name__ == "__main__":
    main()

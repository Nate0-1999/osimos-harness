"""M3OB front-door regressions discovered in the disposable public walk."""

import io
import json
import sys
from dataclasses import replace
from importlib.metadata import PackageNotFoundError
from types import SimpleNamespace

import pytest

from harness import onboarding


@pytest.mark.parametrize("installer", ["uv tool", "pipx"])
def test_standalone_update_names_its_tool_manager(tmp_path, monkeypatch, installer):
    """SD-193 / ADR-019 keeps standalone owners on the upgrade path for their installation."""
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    if installer == "uv tool":
        (tmp_path / "uv-receipt.toml").touch()
    monkeypatch.setattr(
        onboarding, "load_config", lambda: SimpleNamespace(palace_mode="standalone")
    )
    output = io.StringIO()
    assert not onboarding.update_osimos(announce_current=True, stdout=output)
    assert (
        output.getvalue().strip()
        == f"Update standalone Harness with {installer} upgrade osimos-harness."
    )


@pytest.mark.usefixtures("memory_package")
def test_offline_init_never_discovers_or_downloads_and_uses_only_local_models(
    tmp_path, monkeypatch
):
    """P4.1 / FL-164 must work with no external network or provider key."""

    def unexpected(*args, **kwargs):
        raise AssertionError("offline initialization attempted discovery or download")

    monkeypatch.setattr(onboarding, "_discover_cloud_palace", unexpected)
    monkeypatch.setattr(onboarding, "_ensure_tool_runtimes", unexpected)
    onboarding.init_osimos(
        home=tmp_path,
        offline=True,
        verification=True,
        environ={},
        prompt=unexpected,
        stdout=io.StringIO(),
    )
    config = onboarding.load_config(home=tmp_path)
    assert config.palace_mode == "local"
    assert config.principal_id.startswith("osimos-verification-")
    assert config.openrouter_api_key == ""
    environment = config.process_environment({"OPENROUTER_API_KEY": "must-not-be-used"})
    assert environment["OPENROUTER_API_KEY"] == ""
    assert environment["CHAT_MODEL"] == "openai:qwen3:1.7b"
    assert environment["SPINE_EMBED_BASE_URL"] == "http://127.0.0.1:11434/v1"


def test_update_selects_latest_complete_pair_and_repairs_a_partial_install(tmp_path, monkeypatch):
    """P4.1 / FL-167 updates the two distributions together without downgrades."""
    config = onboarding.OsimosConfig(
        home=tmp_path,
        openrouter_api_key="fixture",
        spine_token="fixture",
        database_password="fixture",
        machine_id="fixture",
    )
    monkeypatch.setattr(onboarding, "load_config", lambda: config)
    monkeypatch.setattr(
        onboarding,
        "distribution_version",
        lambda name: "0.1.32" if name == "osimos-memory" else "0.1.31",
    )

    class Response:
        def __init__(self, url):
            self.url = url

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            releases = {"0.1.32": [{"yanked": False}], "0.1.34": [{"yanked": True}]}
            if "osimos-memory" in self.url:
                releases["0.1.33"] = [{"yanked": False}]
            return json.dumps({"releases": releases}).encode()

    monkeypatch.setattr(onboarding.urllib.request, "urlopen", lambda url, **kwargs: Response(url))
    monkeypatch.setattr(onboarding.shutil, "which", lambda name: "/bin/uv")
    commands = []
    monkeypatch.setattr(onboarding, "_run", commands.append)
    assert onboarding.update_osimos(prompt=lambda _: "yes", stdout=io.StringIO())
    assert commands[0][-2:] == ["osimos-memory==0.1.32", "osimos-harness==0.1.32"]
    monkeypatch.setattr(onboarding, "distribution_version", lambda name: "0.1.32")
    current = io.StringIO()
    assert onboarding.update_osimos(stdout=current, announce_current=True) is False
    assert current.getvalue().splitlines() == [
        "osimos-memory: installed 0.1.32, PyPI: 0.1.33.",
        "osimos-harness: installed 0.1.32, PyPI: 0.1.32.",
        "Latest matching release: 0.1.32. Keeping the installed pair.",
    ]
    monkeypatch.setattr(onboarding, "load_config", lambda: replace(config, local_model="local"))
    assert onboarding.update_osimos(prompt=lambda _: "yes", stdout=io.StringIO()) is False
    assert len(commands) == 1


_ARCHIVE = {
    "format": "nocturne-memories-v1",
    "principal_id": "local",
    "memories": [],
    "revisions": [],
    "edges": [],
    "queue": [],
    "decisions": [],
}


@pytest.mark.parametrize("announce", [False, True])
@pytest.mark.parametrize("error", [PackageNotFoundError("osimos-harness"), PermissionError()])
def test_update_keeps_running_when_installed_metadata_is_unavailable(monkeypatch, announce, error):
    """P4.1 / FL-167 lets startup continue with the installed pair when version discovery fails."""
    monkeypatch.setattr(onboarding, "load_config", lambda: SimpleNamespace(local_model=""))
    monkeypatch.setattr(
        onboarding.urllib.request,
        "urlopen",
        lambda *a, **kw: io.BytesIO(b'{"releases":{"1.0":[{}]}}'),
    )

    def installed(package):
        if package == "osimos-harness":
            raise error
        return "0.1.117"

    monkeypatch.setattr(onboarding, "distribution_version", installed)
    output = io.StringIO()
    assert not onboarding.update_osimos(announce_current=announce, stdout=output)
    assert "Could not read the installed version of osimos-harness" in output.getvalue()


@pytest.mark.usefixtures("memory_package")
def test_archive_cli_posts_both_formats_byte_for_byte(tmp_path, monkeypatch):
    """A-071: a previous Palace must receive the original file, with actionable local refusals."""

    from harness import cli

    cfg = onboarding.OsimosConfig(tmp_path, "broker", "token", "db", "machine")
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    file = tmp_path / "archive.json"
    sent = []

    class Response(io.BytesIO):
        headers = {}

    def submit(req, **kwargs):
        sent.append(req.data)
        return Response(b'{"memories":0}')

    monkeypatch.setattr(cli.urllib.request, "urlopen", submit)
    for name in ("nocturne-memories-v1", "osimos-memories-v1"):
        file.write_text(json.dumps({**_ARCHIVE, "format": name}, indent=3) + "\n")
        cli.memory_archive_osimos("import", file)
        assert sent[-1] == file.read_bytes()
    assert len(sent) == 2


@pytest.mark.usefixtures("memory_package")
def test_readable_archive_reports_the_failed_validation(tmp_path, monkeypatch):
    """A-071: identify malformed input, foreign principals and missing lineage."""
    import pytest

    from harness import cli

    cfg = onboarding.OsimosConfig(tmp_path, "broker", "token", "db", "machine")
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    file = tmp_path / "archive.json"
    for data, why in [
        (b"{", "JSON"),
        (json.dumps({**_ARCHIVE, "format": "unknown"}).encode(), "format"),
        (json.dumps({**_ARCHIVE, "principal_id": "other"}).encode(), "different principal"),
        (
            json.dumps(
                {**_ARCHIVE, "queue": [{"principal_id": "local", "candidate_memory_id": "missing"}]}
            ).encode(),
            "incomplete review lineage",
        ),
    ]:
        file.write_bytes(data)
        with pytest.raises(onboarding.OnboardingError, match=why):
            cli.memory_archive_osimos("import", file)


@pytest.mark.usefixtures("memory_package")
def test_archive_export_keeps_omission_warnings_from_either_peer(tmp_path, monkeypatch):
    """A-071: both peers' omission counts reach the owner and a 422 cannot identify a release."""
    from harness import cli

    cfg = onboarding.OsimosConfig(tmp_path, "broker", "token", "db", "machine")
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    for brand in ("Nocturne", "Osimos"):

        class Response(io.BytesIO):
            headers = {f"X-{brand}-Omitted-Curator-Cards": "3"}

        def fetch(req, **kw):
            return Response(json.dumps(_ARCHIVE).encode())

        monkeypatch.setattr(cli.urllib.request, "urlopen", fetch)
        path = tmp_path / brand
        output = io.StringIO()
        cli.memory_archive_osimos("export", path, stdout=output)
        assert json.loads(path.read_bytes())["format"] == "nocturne-memories-v1"
        assert "incomplete review history: 3" in output.getvalue()


@pytest.mark.usefixtures("memory_package")
def test_matching_palace_422_does_not_prescribe_an_upgrade(tmp_path, monkeypatch):
    """A-071: an HTTP validation error has no peer-version information."""
    import urllib.error

    import pytest

    from harness import cli

    cfg = onboarding.OsimosConfig(tmp_path, "broker", "token", "db", "machine")
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    path = tmp_path / "archive"
    path.write_text(json.dumps(_ARCHIVE))

    def refuse(req, **kwargs):
        problem = {
            "title": "Unprocessable Content",
            "status": 422,
            "detail": "The request does not match the endpoint contract.",
            "instance": "/v1/memories/import",
        }
        raise urllib.error.HTTPError(
            req.full_url, 422, "Unprocessable", {}, io.BytesIO(json.dumps(problem).encode())
        )

    monkeypatch.setattr(cli.urllib.request, "urlopen", refuse)
    with pytest.raises(
        onboarding.OnboardingError,
        match=r"request \(HTTP 422\).*does not match the endpoint contract",
    ):
        cli.memory_archive_osimos("import", path)


def test_update_names_unpublished_projects_and_keeps_the_install(monkeypatch):
    """P4.1 / FL-167: an absent package on PyPI cannot produce a matched upgrade."""
    from types import SimpleNamespace
    from urllib.error import HTTPError

    seen = []

    def missing(url, **kwargs):
        seen.append(url)
        raise HTTPError(url, 404, "Not Found", {}, None)

    monkeypatch.setattr(onboarding, "load_config", lambda: SimpleNamespace(local_model=""))
    monkeypatch.setattr(onboarding, "distribution_version", lambda name: "0.1.117")
    monkeypatch.setattr(onboarding.urllib.request, "urlopen", missing)
    output = io.StringIO()
    assert not onboarding.update_osimos(stdout=output, announce_current=True)
    assert seen == [f"https://pypi.org/pypi/{p}/json" for p in ("osimos-memory", "osimos-harness")]
    assert output.getvalue().count("installed 0.1.117, PyPI: no published stable release") == 2
    assert "Keeping the installed pair" in output.getvalue()

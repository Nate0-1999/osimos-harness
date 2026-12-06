"""Named Palace isolation and the irreversible-delete boundary."""

import io
import json
from dataclasses import replace

import pytest

from harness.onboarding import OnboardingError, OsimosConfig, _write_config, load_config
from harness.palaces import PalaceCloud, palace_home, palace_osimos


def test_palace_name_reaches_sandboxed_modules_without_credentials():
    """SPEC D.2 166 / ADR-023: the public rack exposes only the selected Palace name."""
    from fastapi.testclient import TestClient

    from harness.daemon import create_app

    with TestClient(create_app(palace_name="test-learning")) as client:
        assert client.get("/v1/rack/query?resource=palace").json() == {
            "status": "live",
            "as_of": None,
            "data": "test-learning",
        }


def test_selection_preserves_main_identity_and_separates_journals(tmp_path, monkeypatch):
    """SPEC D.2 166: selecting another Palace never reuses main's local journal or identity."""
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path))
    main = OsimosConfig(tmp_path, "broker", "main-token", "db", "main-machine")
    _write_config(main)
    original = (tmp_path / "env").read_bytes()
    other = palace_home(tmp_path, "test-learning")
    _write_config(
        replace(
            main,
            home=other,
            palace_name="test-learning",
            spine_token="other-token",
            principal_id="other-owner",
        )
    )

    class Cloud:
        def services(self):
            return {name: {} for name in ("main", "test-learning")}

    palace_osimos("use", "test-learning", cloud=Cloud(), stdout=io.StringIO())
    selected = load_config()
    assert selected.home == other
    assert selected.principal_id == "other-owner"
    assert selected.process_environment()["OSIMOS_PALACE_NAME"] == "test-learning"
    palace_osimos("use", "main", cloud=Cloud(), stdout=io.StringIO())
    assert load_config().home == tmp_path
    assert (tmp_path / "env").read_bytes() == original


def test_main_and_invalid_names_refuse_before_cloud_mutation(tmp_path):
    """SPEC D.2 166: the main Palace cannot be dropped, including path/SQL aliases."""
    for name in ("main", "../main", "MAIN", "a/b", "x;drop database spine"):
        with pytest.raises(OnboardingError):
            PalaceCloud.resource(name)


def test_drop_names_count_and_cancel_preserves_everything(tmp_path, monkeypatch):
    """SPEC D.2 166: destructive confirmation identifies the Palace and its memory count."""
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path))
    _write_config(OsimosConfig(tmp_path, "broker", "token", "db", "machine"))
    home = palace_home(tmp_path, "test-learning")
    home.mkdir(parents=True)
    record = {
        "database": "nocturne_palace_test_learning",
        "service": "nocturne-palace-test-learning",
    }
    (home / "custody.json").write_text(json.dumps(record))
    prompts = []

    class Cloud:
        resource = staticmethod(PalaceCloud.resource)

        def memory_count(self, observed):
            assert observed == record
            return 7

        def drop(self, name, observed):
            pytest.fail("cancel must not mutate the cloud")

    palace_osimos(
        "drop",
        "test-learning",
        cloud=Cloud(),
        stdout=io.StringIO(),
        prompt=lambda message: prompts.append(message) or "no",
    )
    assert "test-learning and its 7 memories" in prompts[0]
    assert (home / "custody.json").exists()

    def no_terminal(message):
        raise EOFError

    output = io.StringIO()
    assert (
        palace_osimos("drop", "test-learning", cloud=Cloud(), stdout=output, prompt=no_terminal)
        == 0
    )
    assert output.getvalue() == "Palace kept.\n"
    assert (home / "custody.json").exists()


def test_palace_for_url_names_owner_services_and_nothing_else():
    """SPEC D.2 166: a Palace URL is main, a named Palace, or not one of the owner's."""
    from harness.palaces import palace_for_url

    main = "https://n8-memory-palace-spine-713925718873.us-central1.run.app"
    assert palace_for_url(main) == "main"
    assert PalaceCloud.resource("test-a") == "osimos-palace-test-a"
    assert palace_for_url("https://osimos-palace-test-a-123.us-central1.run.app") == "test-a"
    assert palace_for_url("https://n8-memory-palace-spine-7wq3wmgcoq-uc.a.run.app") == "main"
    assert palace_for_url("https://nocturne-palace-test-m3exf2-7wq3wmgcoq-uc.a.run.app") == (
        "test-m3exf2"
    )
    assert palace_for_url("https://nocturne-palace-test-a-713925718873.us-central1.run.app") == (
        "test-a"
    )
    for foreign in ("https://spine.example.test", "https://other-service-abc-uc.a.run.app", ""):
        assert palace_for_url(foreign) is None


@pytest.mark.usefixtures("memory_package")
def test_remote_init_against_a_named_palace_carries_its_name(tmp_path, monkeypatch):
    """SPEC D.2 166: an identity pointed at a test Palace never reports itself as main."""
    from harness import onboarding

    monkeypatch.setattr(onboarding, "_ensure_tool_runtimes", lambda home, stdout: None)
    for url, name in (
        ("https://nocturne-palace-test-m3exf2-7wq3wmgcoq-uc.a.run.app", "test-m3exf2"),
        ("https://spine.example.test", "main"),
    ):
        home = tmp_path / name
        onboarding.init_osimos(
            home=home,
            remote=url,
            environ={"OPENROUTER_API_KEY": "broker", "SPINE_TOKEN": "bearer"},
            prompt=lambda message: "n",
            stdout=io.StringIO(),
        )
        config = load_config(home=home)
        assert config.palace_name == name
        assert config.process_environment({})["OSIMOS_PALACE_NAME"] == name


@pytest.mark.parametrize("brand", ["nocturne", "osimos"])
@pytest.mark.usefixtures("memory_package")
def test_existing_named_palace_can_be_selected_and_dropped_by_its_record(
    tmp_path, monkeypatch, brand
):
    """SPEC D.2 166: duplicate advice must lead to the recorded service and its own custody."""
    from harness.deploy import CLOUD_RUN_SERVICE

    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path))
    config = OsimosConfig(tmp_path, "broker", "token", "db", "machine")
    _write_config(config)
    cloud = PalaceCloud(config)
    name = "staging"
    resource = f"{brand}-palace-{name}"
    row = {
        "metadata": {"name": resource, "labels": {f"{brand}-palace": name}},
        "spec": {"template": {"spec": {"containers": [{"env": []}]}}},
        "status": {"url": "http://127.0.0.1:8001"},
    }
    main = {"metadata": {"name": CLOUD_RUN_SERVICE}, "status": {"url": config.spine_url}}
    monkeypatch.setattr(cloud, "_json_list", lambda _: [main, row])
    keys = []
    monkeypatch.setattr(cloud, "_access_secret", lambda key: keys.append(key) or "token")
    with pytest.raises(OnboardingError, match="osimos palace use staging"):
        palace_osimos("new", name, cloud=cloud)
    palace_osimos("use", name, cloud=cloud)
    assert keys == [resource + "-token"]
    output = io.StringIO()
    palace_osimos("list", None, cloud=cloud, stdout=output)
    assert "* staging" in output.getvalue()
    palace_osimos("use", "main", cloud=cloud)
    from contextlib import nullcontext
    from unittest.mock import AsyncMock

    import asyncpg

    commands = []
    connection = AsyncMock()
    monkeypatch.setattr(cloud, "command", lambda *args: commands.append(args))
    monkeypatch.setattr(cloud, "memory_count", lambda record: 0)
    monkeypatch.setattr(cloud, "_cloud_sql_proxy", lambda: nullcontext(6543))
    monkeypatch.setattr(cloud, "database_url", lambda name, port: "postgresql://127.0.0.1/test")
    monkeypatch.setattr(asyncpg, "connect", AsyncMock(return_value=connection))
    monkeypatch.setattr(
        cloud,
        "_json_list",
        lambda args: (
            [{"name": resource + "-token"}, {"name": resource + "-database"}]
            if "secrets" in args
            else [main, row]
        ),
    )
    labels = row["metadata"].pop("labels")
    with pytest.raises(OnboardingError, match="Check its recorded service"):
        palace_osimos("drop", name, cloud=cloud, prompt=lambda _: name)
    assert commands == []
    row["metadata"]["labels"] = labels
    palace_osimos("drop", name, cloud=cloud, prompt=lambda _: name)
    database = resource.replace("-", "_")
    assert [command[:3] for command in commands] == [
        ("run", "services", "delete"),
        ("sql", "databases", "delete"),
        ("secrets", "delete", resource + "-token"),
        ("secrets", "delete", resource + "-database"),
    ]
    assert commands[0][3] == resource and commands[1][3] == database
    assert connection.execute.await_args.args[1] == database
    assert not palace_home(tmp_path, name).exists()
    row["metadata"].pop("labels")
    with pytest.raises(OnboardingError, match="Check its recorded service"):
        palace_osimos("new", name, cloud=cloud)

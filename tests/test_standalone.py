import importlib.util
import io

import pytest

from harness import __version__
from harness.cli import main
from harness.config import HarnessSettings
from harness.daemon import create_dev_app
from harness.onboarding import OnboardingError


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_missing_memory_refuses_configured_home_before_profile_upgrade(tmp_path, monkeypatch, mode):
    """SD-178 / P4.1 protects an existing Palace profile across a bare Harness upgrade."""
    profile = tmp_path / "env"
    original = f'OSIMOS_CONFIG_VERSION="5"\nOSIMOS_PALACE_MODE="{mode}"\n'
    profile.write_text(original)
    profile.chmod(0o600)
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path))
    real_find = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name: None if name == "spine" else real_find(name)
    )
    remedy = f"pipx inject osimos-harness 'osimos-memory=={__version__}'"
    error = io.StringIO()
    assert main(["up", "--no-open"], stderr=error) == 2
    assert len(error.getvalue().splitlines()) == 1 and remedy in error.getvalue()
    with pytest.raises(OnboardingError) as refused:
        create_dev_app(settings=HarnessSettings(osimos_home=tmp_path))
    assert remedy in str(refused.value)
    assert list(tmp_path.iterdir()) == [profile] and profile.read_text() == original


def test_tokenless_daemon_starts_without_palace_workers(tmp_path, monkeypatch):
    """SD-178 / P4.1 keeps a missing Memory installation from blocking the chat loop."""
    from fastapi.testclient import TestClient

    monkeypatch.delenv("SPINE_TOKEN", raising=False)
    with TestClient(create_dev_app(settings=HarnessSettings(osimos_home=tmp_path))) as client:
        assert client.get("/v1/capabilities").json()["memory"] is False
        assert "curator" not in client.get("/v1/model-policies").json()["policies"]
    assert not (tmp_path / "local-copy.sqlite3").exists()

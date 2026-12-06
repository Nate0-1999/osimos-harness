import pytest


@pytest.fixture
def memory_package():
    """These integration cases exercise installed Palace code or configured profiles."""
    return pytest.importorskip("spine", reason="Requires the Memory extra")

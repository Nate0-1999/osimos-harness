"""OSIMOS local harness and onboarding package."""

import importlib.util

__version__ = "0.1.115"


def memory_installed() -> bool:
    return importlib.util.find_spec("spine") is not None

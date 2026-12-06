"""Model, prompt and workflow definitions shared by the two distributions."""

import sys
from importlib import import_module

from harness import memory_installed

if memory_installed():
    # Register the same modules under both names, including their exceptions and models.
    for name in ("installation", "jobs", "model_policy", "prompt", "summary", "tokens"):
        module = import_module(f"spine._shared.{name}")
        sys.modules[f"{__name__}.{name}"] = module
        globals()[name] = module

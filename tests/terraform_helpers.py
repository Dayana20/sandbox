"""Load the plan checker, which lives beside the Terraform code."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

SCRIPT = Path(__file__).parent.parent / "infra" / "terraform" / "scripts" / "check_plan.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_plan", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_plan = _load()

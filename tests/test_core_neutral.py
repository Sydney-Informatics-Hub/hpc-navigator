from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from tests.conftest import REPO


def _checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_core_neutral", REPO / "tools" / "check_core_neutral.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_core_neutral"] = module
    spec.loader.exec_module(module)
    return module


def test_core_is_scheduler_neutral() -> None:
    assert _checker().main() == 0


def test_the_check_catches_a_scheduler_import_and_name(tmp_path: Path) -> None:
    checker = _checker()
    bad = tmp_path / "bad.py"
    bad.write_text("from hpcnav.adapters.fake import FakeAdapter\nimport hpcnav.adapters.base\n")
    problems = checker.bad_imports(bad)
    assert len(problems) == 2 and "hpcnav.adapters.fake" in problems[0]
    assert checker.NAMES.search("use the SLURM_JOB_ID") and checker.NAMES.search("Run:ai 2.25")
    assert not checker.NAMES.search("a running job")

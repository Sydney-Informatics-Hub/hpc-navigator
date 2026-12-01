"""Build hook: ship the repository's ``wrappers/hpcnav-run`` as a script, so
``pip install hpcnav-job`` puts it on the job's PATH next to the Python package.

The master lives at the repository root. Built from the repository, the sdist carries a copy
under ``_repo/``; built from an sdist, the wheel takes that copy.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

WRAPPER = "wrappers/hpcnav-run"


class Wrapper(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        here = Path(self.root)
        repo = here.parent.parent
        in_repo = (repo / "packages" / "hpcnav-job").resolve() == here.resolve()
        script = (repo if in_repo else here / "_repo") / WRAPPER
        if self.target_name == "sdist":
            if in_repo:
                build_data.setdefault("force_include", {})[str(script)] = f"_repo/{WRAPPER}"
            return
        if version == "editable":
            return
        if not script.is_file():
            raise RuntimeError(f"hpcnav-job: {script} is missing; build from the repository")
        build_data.setdefault("shared_scripts", {})[str(script)] = "hpcnav-run"

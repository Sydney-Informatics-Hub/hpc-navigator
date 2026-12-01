"""Build hook: put the repository's shared folders and the built web pages into ``hpcnav``.

The masters live at the repository root (``schema/``, ``sites/``, ``institutions/``, ``domains/``,
``agent-guide/``, ``templates/``, ``wrappers/``, and the pages ``npm run build`` writes to
``web/dist/``), outside this package's folder. Built from the repository, the sdist carries
copies under ``_repo/`` and the wheel takes them from the root; built from an sdist, the wheel
takes the copies. So ``uv build`` works both ways, and there is
still only one copy to edit.

The wheel's pages go to ``hpcnav/server/static/``. Without a web build the wheel still builds,
showing a page that says how to build them; ``HPCNAV_REQUIRE_WEB=1`` (the release script sets
it) makes that an error instead, so a release never ships without its pages.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

FOLDERS = {
    "schema": "_bundled/schema",
    "sites": "_bundled/sites",
    "institutions": "_bundled/institutions",
    "domains": "_bundled/domains",
    "agent-guide": "_bundled/agent-guide",
    "templates": "_bundled/templates",
    "wrappers": "_bundled/wrappers",
}
PAGES = "web/dist"
SKIP = {"__pycache__", ".DS_Store", ".pytest_cache", ".mypy_cache"}


def _files(folder: Path) -> list[Path]:
    return sorted(
        p
        for p in folder.rglob("*")
        if p.is_file() and not SKIP & set(p.relative_to(folder).parts) and p.name not in SKIP
    )


class Bundle(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return  # a checkout reads the masters where they are (hpcnav.resources)
        here = Path(self.root)
        repo = here.parent.parent
        in_repo = (repo / "packages" / "hpcnav").resolve() == here.resolve()
        source = repo if in_repo else here / "_repo"
        include: dict[str, str] = build_data.setdefault("force_include", {})

        pages = source / PAGES
        has_pages = (pages / "index.html").is_file()
        if not has_pages and os.environ.get("HPCNAV_REQUIRE_WEB") == "1":
            raise RuntimeError(f"no web build at {pages}: run `cd web && npm ci && npm run build`")

        if self.target_name == "sdist":
            if not in_repo:
                return  # an sdist of an sdist keeps what it already carries
            wanted = {name: f"_repo/{name}" for name in FOLDERS}
            if has_pages:
                wanted[PAGES] = f"_repo/{PAGES}"
        else:
            wanted = {name: f"hpcnav/{target}" for name, target in FOLDERS.items()}
            if has_pages:
                wanted[PAGES] = "hpcnav/server/static"
            else:
                self.app.display_warning(
                    "hpcnav: no web build found; the wheel's dashboard will say how to build it"
                )
        for name, target in wanted.items():
            folder = source / name
            if not folder.is_dir():
                raise RuntimeError(f"hpcnav: {folder} is missing; build from the repository")
            for f in _files(folder):
                include[str(f)] = f"{target}/{f.relative_to(folder).as_posix()}"

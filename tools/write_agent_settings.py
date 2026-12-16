"""Write agent-settings/ (committed; a test fails when it drifts) from the repository's own
Apollo config and pack. `hpcnav agent-files` uses your site config instead, so its output names
your project: fine for your own agent, not for the repository.

    uv run python tools/write_agent_settings.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def main(out: Path = REPO / "agent-settings") -> int:
    with tempfile.TemporaryDirectory() as empty:
        os.environ["HPCNAV_HOME"] = empty  # none of your own config, additions or domain packs
        from hpcnav.agentfiles import build, write
        from hpcnav.cli import cli
        from hpcnav.site import load_site_config, site_pack

        site, _ = load_site_config(REPO / "sites" / "apollo" / "site.yaml")
        paths = write(build(site, site_pack("apollo"), cli), out)
    print(f"wrote {len(paths)} files in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

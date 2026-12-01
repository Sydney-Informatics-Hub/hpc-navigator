"""Write the dashboard API's OpenAPI schema to schema/api/openapi.json (committed; the web
client is generated from it with ``npm run gen:api`` in web/). A test fails when it drifts.

    uv run python tools/export_openapi.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from hpcnav.server import create_app

OUT = Path(__file__).resolve().parent.parent / "schema" / "api" / "openapi.json"


def render() -> str:
    return json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n"


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(), encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

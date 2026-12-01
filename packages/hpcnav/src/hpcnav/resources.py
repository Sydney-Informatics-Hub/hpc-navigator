"""Find the schema, site, institution, domain, template and wrapper folders, in an installed
wheel or a checkout.

The wheel carries copies under ``hpcnav/_bundled/``. In a checkout (editable install, tests) the
masters at the repository root are used, so there is only ever one copy to edit.
"""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

_HERE = Path(__file__).resolve().parent


@cache
def _root(name: str) -> Path:
    bundled = _HERE / "_bundled" / name
    if bundled.is_dir():
        return bundled
    for parent in _HERE.parents:
        candidate = parent / name
        if candidate.is_dir() and (parent / "packages" / "hpcnav").is_dir():
            return candidate
    raise FileNotFoundError(f"hpcnav: cannot find its {name}/ folder; the installation is broken")


def schema_dir() -> Path:
    """The ``schema/`` folder with the four versioned contracts."""
    return _root("schema")


def sites_dir() -> Path:
    """The folder of bundled site folders (``sites/<name>/``)."""
    return _root("sites")


def institutions_dir() -> Path:
    """The bundled institution pages (``institutions/<id>.md``): what each university offers."""
    return _root("institutions")


def templates_dir() -> Path:
    """The starter job specs that ``hpcnav new-job`` copies (``templates/jobs/``)."""
    return _root("templates") / "jobs"


def domains_dir() -> Path:
    """The bundled domain packs, one folder per field of research (``domains/<name>/``)."""
    return _root("domains")


def wrapper_script() -> Path:
    """``hpcnav-run``, the protecting wrapper, for adapters that carry it into the job."""
    return _root("wrappers") / "hpcnav-run"


def web_pages() -> Path | None:
    """The built dashboard pages: inside the wheel, or ``web/dist/`` in a source checkout after
    ``npm run build``. None when neither exists."""
    bundled = _HERE / "server" / "static"
    if (bundled / "index.html").is_file():
        return bundled
    for parent in _HERE.parents:
        dist = parent / "web" / "dist"
        if (parent / "packages" / "hpcnav").is_dir():
            return dist if (dist / "index.html").is_file() else None
    return None


def home() -> Path:
    """The user's HPC Navigator folder: ``$HPCNAV_HOME`` or ``~/.hpcnav``."""
    return Path(os.environ.get("HPCNAV_HOME") or Path.home() / ".hpcnav").expanduser()

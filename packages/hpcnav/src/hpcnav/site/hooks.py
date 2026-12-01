"""Small site overrides (level 2, §5B.1): ``sites/<name>/hooks.py`` at four fixed hook points.

A site's hooks are imported only when that site is configured, and must declare
``plugin_api = 1``. Any other public name in the file is an error, to catch misspelt hooks.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from hpcnav.plugins import PluginError, check_api

HOOK_NAMES = ("before_submit", "map_state", "doctor_checks", "transfer_routes")
_ALLOWED = {*HOOK_NAMES, "plugin_api"}


@dataclass(frozen=True)
class SiteHooks:
    site: str
    before_submit: Callable[..., Any] | None = None
    map_state: Callable[..., Any] | None = None
    doctor_checks: Callable[..., Any] | None = None
    transfer_routes: Callable[..., Any] | None = None
    path: str | None = None


def load_hooks(site: str, folder: Path | None) -> SiteHooks:
    if folder is None or not (folder / "hooks.py").exists():
        return SiteHooks(site=site)
    path = folder / "hooks.py"
    module = _import(site, path)
    check_api(module, f"site {site!r} hooks ({path})")
    public = {n for n in vars(module) if not n.startswith("_")}
    imported = {
        n for n, v in vars(module).items() if isinstance(v, ModuleType) or _is_import(module, v)
    }
    stray = sorted(public - _ALLOWED - imported)
    if stray:
        raise PluginError(
            f"site {site!r} hooks ({path}) define {', '.join(stray)}; "
            f"only {', '.join(HOOK_NAMES)} are hook points (prefix helpers with _)"
        )
    found: dict[str, Any] = {}
    for name in HOOK_NAMES:
        fn = getattr(module, name, None)
        if fn is not None and not callable(fn):
            raise PluginError(f"site {site!r} hooks: {name} must be a function")
        found[name] = fn
    return SiteHooks(site=site, path=str(path), **found)


def _is_import(module: ModuleType, value: Any) -> bool:
    """True for names brought in by ``from x import y`` rather than defined in the file."""
    return getattr(value, "__module__", module.__name__) != module.__name__


def _import(site: str, path: Path) -> ModuleType:
    name = f"hpcnav_site_hooks_{site.replace('-', '_')}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise PluginError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(name, None)
        raise PluginError(f"site {site!r} hooks ({path}) failed to load: {exc}") from exc
    return module

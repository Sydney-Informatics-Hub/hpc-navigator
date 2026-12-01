"""Core finds an outside site, and its adapter and checks, only through entry points (§5A.4)."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from hpcnav import plugins
from hpcnav.cluster import open_adapter
from hpcnav.site import add_site, available_sites, configured_sites, site_folder

ADAPTER = """
from typing import ClassVar
from hpcnav.adapters.base import BaseAdapter, Capabilities

class DummyAdapter(BaseAdapter):
    family: ClassVar[str] = "dummy"
    default_capabilities: ClassVar[Capabilities] = Capabilities()
    def version(self) -> str:
        return "0.1"

class OldAdapter(DummyAdapter):
    family: ClassVar[str] = "old"
    plugin_api = 0

class Liar(DummyAdapter):
    family: ClassVar[str] = "something-else"
"""

SITE = """schema: hpcnav.site/1
site: dummy
display_name: Dummy site from a package
scheduler: {type: dummy, connection: none}
"""


@pytest.fixture
def dummy_dist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Install a tiny site package, the way pip would lay it out, on sys.path."""
    sp = tmp_path / "site-packages"
    pkg = sp / "hpcnav_site_dummy"
    (pkg / "site").mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "from pathlib import Path\nplugin_api = 1\nSITE_DIR = Path(__file__).parent / 'site'\n"
        "def check():\n    return []\ncheck.plugin_api = 1\n"
    )
    (pkg / "adapter.py").write_text(ADAPTER)
    (pkg / "site" / "site.yaml").write_text(SITE)
    (pkg / "broken.py").write_text("raise ImportError('missing dependency')\n")
    dist = sp / "hpcnav_site_dummy-0.1.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: hpcnav-site-dummy\nVersion: 0.1\n")
    (dist / "entry_points.txt").write_text(
        "[hpcnav.sites]\ndummy = hpcnav_site_dummy\n\n"
        "[hpcnav.adapters]\ndummy = hpcnav_site_dummy.adapter:DummyAdapter\n"
        "old = hpcnav_site_dummy.adapter:OldAdapter\n"
        "liar = hpcnav_site_dummy.adapter:Liar\n"
        "broken = hpcnav_site_dummy.broken:Thing\n\n"
        "[hpcnav.doctor_checks]\ndummy-check = hpcnav_site_dummy:check\n"
    )
    monkeypatch.syspath_prepend(str(sp))
    importlib.invalidate_caches()
    return sp


def test_core_ships_its_adapters_as_entry_points() -> None:
    assert {"fake", "none"} <= set(plugins.names("hpcnav.adapters"))


def test_discover_does_not_import(dummy_dist: Path) -> None:
    infos = {i.name: i for i in plugins.discover("hpcnav.adapters")}
    assert infos["dummy"].distribution == "hpcnav-site-dummy" and infos["dummy"].version == "0.1"
    import sys

    assert "hpcnav_site_dummy.broken" not in sys.modules  # listed, never imported


def test_outside_site_is_found_and_added_through_its_entry_point(dummy_dist: Path) -> None:
    assert ("dummy", "package") in {(s.name, s.origin) for s in available_sites()}
    assert site_folder("dummy") == dummy_dist / "hpcnav_site_dummy" / "site"
    add_site("dummy")
    [entry] = configured_sites()
    assert entry.ok and entry.config is not None
    adapter = open_adapter(entry.config)
    assert adapter.family == "dummy" and adapter.version() == "0.1"


def test_plugin_api_mismatch_is_refused_clearly(dummy_dist: Path) -> None:
    with pytest.raises(plugins.PluginError, match="plugin API 0; this hpcnav supports 1"):
        plugins.load("hpcnav.adapters", "old")


def test_a_broken_plugin_raises_a_plugin_error(dummy_dist: Path) -> None:
    with pytest.raises(plugins.PluginError, match="failed to load: missing dependency"):
        plugins.load("hpcnav.adapters", "broken")
    assert plugins.load("hpcnav.adapters", "dummy").family == "dummy"  # others still work


def test_adapter_family_must_match_its_entry_point(dummy_dist: Path) -> None:
    from hpcnav.cluster import adapter_class

    with pytest.raises(plugins.PluginError, match="says its family is 'something-else'"):
        adapter_class("liar")


def test_other_groups(dummy_dist: Path) -> None:
    assert plugins.load("hpcnav.doctor_checks", "dummy-check")() == []
    with pytest.raises(plugins.PluginError, match="no plugin 'nope'"):
        plugins.load("hpcnav.known_errors", "nope")
    with pytest.raises(plugins.PluginError, match="unknown plugin group"):
        plugins.names("hpcnav.everything")

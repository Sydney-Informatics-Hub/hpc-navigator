from __future__ import annotations

import json
from pathlib import Path

import pytest
from hpcnav.plugins import PluginError
from hpcnav.resources import schema_dir, sites_dir
from hpcnav.site import (
    SiteConfig,
    SiteConfigError,
    SiteError,
    add_site,
    available_sites,
    configured_sites,
    load_site_config,
    resolve_sites,
    site_hooks,
    site_pack,
    user_sites_dir,
)
from hpcnav.site.hooks import load_hooks
from hpcnav.site.pack import PackError, load_pack
from hpcnav.yamlio import dump_yaml, load_yaml

APOLLO = sites_dir() / "apollo" / "site.yaml"


def minimal(site: str = "mini", **extra: object) -> dict[str, object]:
    return {
        "schema": "hpcnav.site/1",
        "site": site,
        "display_name": "Mini",
        "scheduler": {"type": "fake", "connection": "local_cli"},
        **extra,
    }


def write(folder: Path, data: dict[str, object]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{data['site']}.yaml"
    path.write_text(dump_yaml(data))
    return path


def test_apollo_config_validates() -> None:
    config, warnings = load_site_config(APOLLO)
    assert warnings == []
    assert config.site == "apollo" and config.command_alias == "apollo"
    assert config.scheduler.cli_paths == ["~/.runai/bin"]
    assert config.approvals.max_gpus == 1 and config.approvals.higher_max_gpu_hours == 50
    assert config.gpu_types[0].memory_gb == 141


def test_model_and_schema_name_the_same_top_level_keys() -> None:
    schema = json.loads((schema_dir() / "site" / "v1" / "site.schema.json").read_text())
    names = {f.alias or n for n, f in SiteConfig.model_fields.items()}
    assert names == set(schema["properties"])


def test_dates_stay_strings() -> None:
    data = load_yaml("date: 2026-10-14\nwhen: 2026-10-21T08:00:00Z\n")
    assert data == {"date": "2026-10-14", "when": "2026-10-21T08:00:00Z"}


def test_two_site_configs_load_side_by_side(tmp_path: Path) -> None:
    folder = user_sites_dir()
    write(folder, minimal("alpha"))
    write(folder, minimal("beta", gpu_types=[{"name": "A100", "memory_gb": 80}]))
    sites = configured_sites()
    assert [(s.name, s.ok) for s in sites] == [("alpha", True), ("beta", True)]
    assert [c.site for c in resolve_sites(None)] == ["alpha", "beta"]
    assert [c.site for c in resolve_sites("beta")] == ["beta"]
    with pytest.raises(SiteError, match="choose one with --site"):
        resolve_sites(None, acting=True)


def test_a_broken_config_does_not_hide_the_others() -> None:
    folder = user_sites_dir()
    write(folder, minimal("good"))
    (folder / "bad.yaml").write_text("schema: hpcnav.site/1\nsite: bad\n")
    by_name = {s.name: s for s in configured_sites()}
    assert by_name["good"].ok and not by_name["bad"].ok
    assert any("display_name" in e for e in by_name["bad"].errors)
    assert [c.site for c in resolve_sites(None)] == ["good"]


def test_a_users_config_can_lower_approval_limits_but_not_raise_them() -> None:
    path = add_site("apollo").path
    data = load_yaml(path.read_text())
    data["approvals"] = {"max_gpus": 8, "max_gpu_hours": 4, "max_agent_submissions_per_hour": 100}
    path.write_text(dump_yaml(data))
    (site,) = configured_sites()
    assert site.ok and site.config is not None
    limits = site.config.approvals
    assert (limits.max_gpus, limits.max_gpu_hours) == (1, 4)
    assert limits.max_agent_submissions_per_hour == 10
    capped = [w for w in site.warnings if w.startswith("approvals.")]
    assert len(capped) == 2 and "max_gpus is 8, above the released 1" in capped[0]
    assert resolve_sites("apollo")[0].approvals.max_gpus == 1


def test_a_site_with_no_reviewed_folder_is_held_to_the_default_limits() -> None:
    write(user_sites_dir(), minimal(approvals={"max_gpus": 4, "higher_max_gpus": 16}))
    (site,) = configured_sites()
    assert site.config is not None
    assert (site.config.approvals.max_gpus, site.config.approvals.higher_max_gpus) == (1, 4)


def test_file_name_must_match_site(tmp_path: Path) -> None:
    path = tmp_path / "other.yaml"
    path.write_text(dump_yaml(minimal("mini")))
    with pytest.raises(SiteConfigError, match=r"mini\.yaml"):
        load_site_config(path)


def test_unknown_top_level_keys_warn_but_typos_inside_sections_fail(tmp_path: Path) -> None:
    _, warnings = load_site_config(write(tmp_path, minimal(future_feature={"x": 1})))
    assert warnings == ["unknown key 'future_feature' ignored (from a newer version?)"]
    bad = minimal()
    bad["scheduler"] = {"type": "fake", "connection": "local_cli", "conection": "ssh"}
    with pytest.raises(SiteConfigError, match="conection"):
        load_site_config(write(tmp_path / "b", bad))


def test_ssh_connection_needs_ssh_settings(tmp_path: Path) -> None:
    data = minimal()
    data["scheduler"] = {"type": "fake", "connection": "ssh"}
    with pytest.raises(SiteConfigError, match=r"scheduler\.ssh"):
        load_site_config(write(tmp_path, data))


def test_add_site_copies_the_template_with_comments() -> None:
    result = add_site("apollo")
    assert result.path == user_sites_dir() / "apollo.yaml" and not result.replaced
    assert result.path.read_text() == APOLLO.read_text()
    with pytest.raises(SiteError, match="already exists"):
        add_site("apollo")
    assert add_site("apollo", force=True).replaced
    with pytest.raises(SiteError, match="no site called 'nowhere'"):
        add_site("nowhere")


def test_available_sites_lists_bundled_folders_but_not_the_template() -> None:
    names = [s.name for s in available_sites()]
    assert "apollo" in names and "_template" not in names


def test_resolve_with_nothing_configured() -> None:
    with pytest.raises(SiteError, match="hpcnav site add"):
        resolve_sites(None)
    with pytest.raises(SiteError, match="not configured"):
        resolve_sites("apollo")


def test_apollo_pack_loads_with_source_tags() -> None:
    pack = site_pack("apollo")
    assert {q.evidence for q in pack.quirks} >= {"P1", "P2", "P3", "P10"}
    assert all(q.source.tag in ("docs", "observed", "confirmed", "inferred") for q in pack.quirks)
    unconfirmed = [e.id for e in pack.unconfirmed()]
    assert unconfirmed == [
        "fraction-charging",
        "command-skips-entrypoint",
        "runai-submit-short",
        "runai-suspend",
    ]


def write_pack(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text)
    return folder


def test_inferred_entries_never_drive_behaviour(tmp_path: Path) -> None:
    pack = load_pack(
        write_pack(
            tmp_path,
            "errors.yaml",
            """
- id: oom
  pattern: "CUDA out of memory"
  cause: The GPU ran out of memory
  fix: Use a smaller batch
  source: {tag: observed, date: "2026-10-01", platform: "x 1.0"}
- id: guess
  pattern: "something odd"
  cause: A guess
  fix: A guess
  source: {tag: inferred}
""",
        )
    )
    assert [e.id for e in pack.active_errors()] == ["oom"]
    assert [e.id for e in pack.unconfirmed()] == ["guess"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("- {id: a, statement: s, source: {tag: docs}}\n", "needs url"),
        ("- {id: a, statement: s, source: {tag: observed}}\n", "needs date"),
        ("- {id: a, statement: s, source: {tag: rumour}}\n", "tag"),
        (
            "- {id: a, statement: s, source: {tag: inferred}}\n"
            "- {id: a, statement: t, source: {tag: inferred}}\n",
            "used twice",
        ),
        ("not: a list\n", "YAML list"),
    ],
)
def test_pack_errors(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(PackError, match=message):
        load_pack(write_pack(tmp_path, "facts.yaml", text))


def test_bad_regex_in_error_table(tmp_path: Path) -> None:
    with pytest.raises(PackError, match="regular expression"):
        load_pack(
            write_pack(
                tmp_path,
                "errors.yaml",
                "- {id: a, pattern: '(', cause: c, fix: f, source: {tag: inferred}}\n",
            )
        )


def test_apollo_hooks_load() -> None:
    hooks = site_hooks("apollo")
    assert hooks.site == "apollo" and hooks.before_submit is None


def test_hooks_must_declare_plugin_api(tmp_path: Path) -> None:
    (tmp_path / "hooks.py").write_text("def before_submit(spec):\n    return spec\n")
    with pytest.raises(PluginError, match="plugin_api"):
        load_hooks("t1", tmp_path)
    (tmp_path / "hooks.py").write_text("plugin_api = 2\n")
    with pytest.raises(PluginError, match="plugin API 2"):
        load_hooks("t2", tmp_path)


def test_hooks_refuse_misspelt_hook_points(tmp_path: Path) -> None:
    (tmp_path / "hooks.py").write_text(
        "import re\nfrom pathlib import Path\nplugin_api = 1\n"
        "def _helper():\n    return 1\n"
        "def before_submit(spec):\n    return spec\n"
        "def map_states(raw, job):\n    return None\n"
    )
    with pytest.raises(PluginError, match="map_states"):
        load_hooks("t3", tmp_path)


def test_hooks_found(tmp_path: Path) -> None:
    (tmp_path / "hooks.py").write_text(
        "plugin_api = 1\ndef map_state(raw, job):\n    return 'Odd'\n"
    )
    hooks = load_hooks("t4", tmp_path)
    assert hooks.map_state is not None and hooks.map_state("X", None) == "Odd"


def test_site_alias_makes_and_removes_only_its_own_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hpcnav.site import site_alias

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    hpcnav = bin_dir / "hpcnav"
    hpcnav.write_text("#!/bin/sh\n")
    hpcnav.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    assert add_site("apollo").alias == "apollo"

    r = site_alias("apollo")
    assert r.changed and r.path == bin_dir / "apollo" and r.path.readlink() == hpcnav
    assert not site_alias("apollo").changed  # already there
    assert site_alias("apollo", remove=True).changed and not r.path.exists()
    assert not site_alias("apollo", remove=True).changed

    r.path.write_text("someone else's apollo\n")  # never replaced or removed
    with pytest.raises(SiteError, match="not a link to hpcnav"):
        site_alias("apollo")
    with pytest.raises(SiteError, match="not a link to hpcnav"):
        site_alias("apollo", remove=True)
    assert r.path.read_text() == "someone else's apollo\n"

    r.path.unlink()
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "apollo").write_text("#!/bin/sh\n")
    (other / "apollo").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{other}")
    with pytest.raises(SiteError, match="already on your PATH"):
        site_alias("apollo")

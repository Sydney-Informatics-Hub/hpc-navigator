from __future__ import annotations

from pathlib import Path

import pytest
from hpcnav.adapters.base import AdapterError, Capabilities
from hpcnav.dialects import get_path, load_dialect, load_dialects, pick_dialect
from hpcnav.states import State


def dialect(folder: Path, name: str, versions: str, **extra: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{name}.yaml"
    body = "".join(f"{k}: {v}\n" for k, v in extra.items())
    p.write_text(f'name: "{name}"\nversions: "{versions}"\n{body}')
    return p


@pytest.fixture
def three(tmp_path: Path) -> Path:
    dialect(tmp_path, "2.24", ">=2.24,<2.25")
    dialect(tmp_path, "2.25", ">=2.25,<2.26")
    dialect(tmp_path, "3.0", ">=3.0,<3.1")
    return tmp_path


@pytest.mark.parametrize(
    ("version", "picked", "warns"),
    [
        ("2.24.9", "2.24", False),
        ("2.25.28", "2.25", False),
        ("2.26.1", "2.25", True),
        ("3.4", "3.0", True),
    ],
)
def test_pick_dialect_uses_nearest_older_with_a_warning(
    three: Path, version: str, picked: str, warns: bool
) -> None:
    d, warning = pick_dialect(load_dialects(three), version)
    assert d.name == picked
    assert (warning is not None) == warns
    if warning:
        assert f"using the {picked} dialect" in warning


def test_a_version_older_than_every_dialect_is_an_error(three: Path) -> None:
    with pytest.raises(AdapterError, match="older than every dialect"):
        pick_dialect(load_dialects(three), "2.20")
    with pytest.raises(AdapterError, match="cannot read"):
        pick_dialect(load_dialects(three), "latest")


def test_dialect_files_are_checked(tmp_path: Path) -> None:
    with pytest.raises(AdapterError, match="lower bound"):
        load_dialect(dialect(tmp_path, "x", "<3"))
    with pytest.raises(AdapterError, match="unknown keys"):
        load_dialect(dialect(tmp_path, "y", ">=1", comands="{}"))
    with pytest.raises(AdapterError, match="is not a valid State"):
        load_dialect(dialect(tmp_path, "z", ">=1", states="{X: exploded}"))


def test_commands_fill_placeholders_as_single_arguments(tmp_path: Path) -> None:
    d = load_dialect(
        dialect(
            tmp_path, "a", ">=1", commands='{show: [sched, show, "{job}"]}', states="{R: running}"
        )
    )
    assert d.command("show", job="x; rm -rf /") == ["sched", "show", "x; rm -rf /"]
    assert d.state("R") is State.RUNNING and d.state("??") is State.UNKNOWN
    with pytest.raises(AdapterError, match="no command"):
        d.command("delete")


def test_get_path() -> None:
    obj = {"a": {"b": [{"c": 1}, {"c": 2}]}, "jobs": [{"x": "first"}]}
    assert get_path(obj, "a.b[].c") == [1, 2]
    assert get_path(obj, "a.b[1].c") == 2
    assert get_path(obj, "jobs[0].x") == "first"
    assert get_path(obj, "jobs[5].x") is None
    assert get_path(obj, "missing.deeper") is None


def test_capability_flags_refuse_unknown_names() -> None:
    caps = Capabilities().with_flags({"can_list": True})
    assert caps.can_list and not caps.can_submit
    with pytest.raises(AdapterError, match="unknown capability flags: can_fly"):
        caps.with_flags({"can_fly": True})

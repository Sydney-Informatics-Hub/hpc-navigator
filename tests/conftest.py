from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def hpcnav_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Every test gets its own ~/.hpcnav, so nothing touches the real one."""
    home = tmp_path / "hpcnav-home"
    monkeypatch.setenv("HPCNAV_HOME", str(home))
    # hpcnav setup writes agent files where Claude and Codex read them: never the real ones
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    yield home

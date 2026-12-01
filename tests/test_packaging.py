"""The wheels researchers install: what they carry, built from the repository and from an sdist
(WP1.9). Slow-ish (a few seconds): builds both packages with uv."""

from __future__ import annotations

import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from tests.conftest import REPO

pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv to build")


def build(package: str, out: Path) -> tuple[zipfile.ZipFile, tarfile.TarFile]:
    """uv build: the sdist from the repository, then the wheel from that sdist."""
    subprocess.run(
        ["uv", "build", "--quiet", str(REPO / "packages" / package), "--out-dir", str(out)],
        check=True,
        capture_output=True,
    )
    [whl] = out.glob("*.whl")
    [sdist] = out.glob("*.tar.gz")
    return zipfile.ZipFile(whl), tarfile.open(sdist)


def test_hpcnav_wheel_carries_the_contracts_sites_and_agent_guide(tmp_path: Path) -> None:
    whl, sdist = build("hpcnav", tmp_path)
    names = whl.namelist()
    for path in (
        "schema/events/v1/event.json",
        "schema/dialect/v1/dialect.schema.json",
        "sites/apollo/site.yaml",
        "institutions/usyd.md",
        "agent-guide/generic.md",
        "templates/jobs/pytorch-hf.yaml",
        "wrappers/hpcnav-run",
    ):
        assert f"hpcnav/_bundled/{path}" in names, path
    assert not [n for n in names if "__pycache__" in n or n.endswith(".DS_Store")]
    # the sdist carries its own copies, so a wheel can be built from it (it just was)
    assert any(n.endswith("_repo/sites/apollo/site.yaml") for n in sdist.getnames())
    if (REPO / "web" / "dist" / "index.html").is_file():
        assert "hpcnav/server/static/index.html" in names


def test_hpcnav_job_wheel_carries_the_wrapper(tmp_path: Path) -> None:
    whl, _ = build("hpcnav-job", tmp_path)
    [info] = [i for i in whl.infolist() if i.filename.endswith(".data/scripts/hpcnav-run")]
    assert info.external_attr >> 16 & 0o111, "hpcnav-run must stay executable"
    assert whl.read(info).startswith(b"#!/usr/bin/env bash")

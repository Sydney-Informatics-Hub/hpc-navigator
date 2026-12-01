"""The doctor's storage checks: the project's storage mounted in a job where the site config
says, the researcher's folder there, and room left, from the last measurement (fast) or a new
one in a free CPU job (``hpcnav doctor --storage``)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from click.testing import CliRunner
from hpcnav.cli import cli
from hpcnav.cluster import open_adapter
from hpcnav.doctor.checks import storage
from hpcnav.events import format_time
from hpcnav.mover import SPACE_KEY, measure_space
from hpcnav.site import resolve_sites, user_sites_dir
from hpcnav.store import Store
from hpcnav.yamlio import dump_yaml, load_yaml

from tests.test_actions import site
from tests.test_read_commands import fake_site

__all__ = ["fake_site", "site"]  # fixtures, used by name below

GB = 1000**3


def measured(**changes: Any) -> dict[str, Any]:
    return {
        "root": "/scratch/p/me",
        "measured_at": format_time(datetime.now(UTC)),
        "folders": [],
        "free_bytes": 400 * GB,
        "total_bytes": 1000 * GB,
        "mount": "/scratch/p",
        "mounted": True,
        "folder_missing": False,
    } | changes


def demo() -> Any:
    [cfg] = resolve_sites("demo")
    return cfg


def by_id(checks: list[Any]) -> dict[str, Any]:
    return {c.id: c for c in checks}


def test_mounted_with_room_passes(site: Path) -> None:
    checks = by_id(storage(demo(), measured(), fresh=True))
    assert checks["storage-mounted"].status == "pass"
    assert "mounted at /scratch/p in a job" in checks["storage-mounted"].message
    assert checks["storage-space"].status == "pass"
    assert checks["storage-space"].message.startswith("400.0 GB free of 1.0 TB (40 %")


def test_not_mounted_or_no_folder_fails_with_the_fix(site: Path) -> None:
    [c] = storage(demo(), measured(mounted=False), fresh=True)
    assert c.status == "fail" and "isn't a file system of its own" in c.message
    assert c.fix == "check storage.claim and storage.mount in your site config"
    assert c.check == "in a free CPU job: df -kP /scratch/p" and c.evidence
    # df gave nothing usable: unknown, so a warning that says so, not a failure (E1, 2026-11-05)
    [c] = storage(demo(), measured(mounted=None), fresh=True)
    assert c.status == "warn" and c.message.startswith("couldn't confirm")
    [c] = storage(demo(), measured(folder_missing=True, free_bytes=None), fresh=True)
    assert c.status == "fail" and "isn't on the storage" in c.message


def test_little_room_warns_then_fails(site: Path) -> None:
    space = by_id(storage(demo(), measured(free_bytes=50 * GB), fresh=False))["storage-space"]
    assert space.status == "warn" and "hpcnav space" in (space.fix or "")
    space = by_id(storage(demo(), measured(free_bytes=10 * GB), fresh=False))["storage-space"]
    assert space.status == "fail"


def test_an_old_measurement_says_how_to_measure_again(site: Path) -> None:
    old = format_time(datetime.now(UTC) - timedelta(days=9))
    space = by_id(storage(demo(), measured(measured_at=old), fresh=False))["storage-space"]
    assert "measured 9 days ago; hpcnav doctor --storage measures again" in space.message


def test_the_measurement_sees_a_mount_and_a_missing_folder(site: Path, tmp_path: Path) -> None:
    adapter = open_adapter(demo())
    (tmp_path / "work").mkdir(exist_ok=True)
    m = measure_space(adapter, str(tmp_path / "work"), mount="/")
    assert m["mounted"] is True and m["folder_missing"] is False and m["total_bytes"]
    m = measure_space(adapter, str(tmp_path / "work"), mount=str(tmp_path))
    assert m["mounted"] is False  # a folder in the image's file system, not a mount
    m = measure_space(adapter, str(tmp_path / "nowhere"), mount="/")
    assert m["folder_missing"] is True and m["folders"] == []


def doctor(*args: str) -> dict[str, Any]:
    result = CliRunner().invoke(cli, ["doctor", "--json", "--site", "demo", *args])
    return json.loads(result.output)["data"]["sites"][0]  # type: ignore[no-any-return]


def test_doctor_reads_the_last_measurement_or_measures_with_storage(site: Path) -> None:
    report = doctor()
    assert not {"storage-mounted", "storage-space"} & {c["id"] for c in report["checks"]}
    assert any("not measured yet (hpcnav doctor --storage" in s for s in report["skipped"])

    path = user_sites_dir() / "demo.yaml"
    data = load_yaml(path.read_text())
    data["storage"]["mount"] = "/"
    path.write_text(dump_yaml(data))
    checks = {c["id"]: c for c in doctor("--storage")["checks"]}
    assert checks["storage-mounted"]["status"] == "fail"  # the folder isn't made yet
    assert "isn't on the storage" in checks["storage-mounted"]["message"]
    Path(data["storage"]["workdir"]).mkdir(parents=True)
    checks = {c["id"]: c for c in doctor("--storage")["checks"]}
    assert checks["storage-mounted"]["status"] == "pass", checks["storage-mounted"]
    assert "measured just now" in checks["storage-space"]["message"]
    with Store() as s:
        assert s.get_setting(SPACE_KEY.format(site="demo"))["mounted"] is True
    checks = {c["id"]: c for c in doctor()["checks"]}  # later runs read it, no job
    assert "measured today" in checks["storage-space"]["message"]

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner
from hpcnav import __version__
from hpcnav.cli import cli as main
from hpcnav.events import new
from hpcnav.site import user_sites_dir


def run(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(main, list(args))
    return result.exit_code, result.output


def test_version() -> None:
    code, out = run("--version")
    assert code == 0 and __version__ in out


def test_site_add_and_list() -> None:
    code, out = run("site", "list")
    assert code == 0 and "No sites configured" in out and "apollo" in out
    code, out = run("site", "add", "apollo")
    assert code == 0 and "Added apollo" in out and "never deletes" in out
    assert (user_sites_dir() / "apollo.yaml").exists()
    code, out = run("site", "add", "apollo", "--json")
    data = json.loads(out)
    assert code == 2 and not data["ok"] and "already exists" in data["errors"][0]
    code, out = run("site", "list", "--json")
    data = json.loads(out)
    assert code == 0 and data["data"]["configured"][0]["site"] == "apollo"
    assert data["data"]["configured"][0]["scheduler"] == "runai"


def test_site_list_warns_about_a_broken_config() -> None:
    user_sites_dir().mkdir(parents=True)
    (user_sites_dir() / "broken.yaml").write_text("schema: hpcnav.site/1\n")
    code, out = run("site", "list", "--json")
    assert code == 2 and json.loads(out)["data"]["configured"][0]["ok"] is False


def test_events_validate(tmp_path: Path) -> None:
    good = new("progress", site="apollo", source="hpcnav-job", payload={"done": 1}).to_json()
    f = tmp_path / "pod-0.jsonl"
    f.write_text(good + "\n")
    code, out = run("events", "validate", str(f))
    assert code == 0 and "1 of 1 events valid" in out
    f.write_text(good + '\n{"kind": "progress"}\n')
    code, out = run("events", "validate", str(f), "--json")
    data = json.loads(out)
    assert code == 2 and data["data"][0]["problems"][0]["line"] == 2


def test_store_rebuild(tmp_path: Path) -> None:
    folder = tmp_path / "events" / "job"
    folder.mkdir(parents=True)
    ev = new(
        "job.state",
        site="apollo",
        source="hpcnav-job",
        payload={"to": "running"},
        subject={"type": "workload", "id": "w-1"},
    )
    (folder / "pod-0.jsonl").write_text(ev.to_json() + "\nnot json\n")
    db = tmp_path / "store.db"
    code, out = run(
        "store", "rebuild", "--from", str(tmp_path / "events"), "--db", str(db), "--json"
    )
    data = json.loads(out)
    assert code == 1 and data["data"]["events"] == 1 and data["data"]["bad_lines"] == 1
    code, out = run("store", "rebuild", "--db", str(db))
    assert code == 0 and "Replayed 1 events into 1 jobs" in out

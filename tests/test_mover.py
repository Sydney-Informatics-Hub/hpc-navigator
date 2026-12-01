"""The data mover (WP2.3): endpoints kept inside their allowed roots, routes, manifests, and
sftp and downloads from plan to check, against the fake cluster (its check jobs run here)."""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from hpcnav import actions, alerts
from hpcnav.actions import ActionRefused
from hpcnav.actions import move as m
from hpcnav.adapters.fake import slurm_stub
from hpcnav.cluster import open_adapter
from hpcnav.mover import MoveRefused, choose, parse_endpoint
from hpcnav.mover.manifest import Manifest, build, builder_source, compare, parse
from hpcnav.queries import SiteView
from hpcnav.site import resolve_sites, user_sites_dir
from hpcnav.store import Store
from hpcnav.yamlio import dump_yaml, load_yaml

from tests.test_actions import always_yes, ctx
from tests.test_read_commands import fake_site, run

__all__ = ["fake_site"]  # a fixture, used by name below

DATA = {"a.txt": "alpha\n", "sub/b.bin": "beta" * 100, "sub/deeper/c.csv": "x,y\n1,2\n"}


@pytest.fixture
def site(fake_site: Path, tmp_path: Path) -> Path:
    """The demo site with its storage, an "rds" remote and the routes in the site's order."""
    path = user_sites_dir() / "demo.yaml"
    data = load_yaml(path.read_text())
    (tmp_path / "work").mkdir()
    (tmp_path / "rds" / "PRJ-x" / "data").mkdir(parents=True)
    data["storage"] = {
        "workdir_env": "WORKDIR",
        "workdir": str(tmp_path / "work"),
        "events_dir": "$WORKDIR/.hpcnav/events",
    }
    data["scheduler"]["free_cpu_jobs"] = True
    data["transfer_routes"] = ["globus", "sftp", "in_pod_download"]
    data["transfer"] = {
        "remotes": {"rds": {"host": "rds.example.org", "roots": [str(tmp_path / "rds")]}},
        "workspace": "data-transfer-workspace",
    }
    path.write_text(dump_yaml(data))
    return tmp_path


def fill(root: Path, files: dict[str, str] = DATA) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def cfg() -> Any:
    [c] = resolve_sites("demo")
    return c


# Endpoints and routes


def test_endpoints_stay_inside_their_roots(site: Path) -> None:
    c = cfg()
    assert parse_endpoint("cluster:data/run1", c).path == f"{site}/work/data/run1"
    assert parse_endpoint(f"rds:{site}/rds/PRJ-x/data", c).remote == "rds"
    for bad, words in (
        ("cluster:../elsewhere", "outside the cluster's storage"),
        ("cluster:/etc", "outside the cluster's storage"),
        (f"rds:{site}/rds/../secrets", "outside what transfers may use"),
        ("rds:/rds", "outside what transfers may use"),
        ("ftp:/x", "not a place this site knows"),
        ("http://example.org/x", "plain http"),
        ("data/run1", "doesn't say where"),
    ):
        with pytest.raises(MoveRefused, match=words):
            parse_endpoint(bad, c)


def test_the_first_route_that_fits_is_used(site: Path) -> None:
    c = cfg()
    rds, here = parse_endpoint(f"rds:{site}/rds/PRJ-x/data", c), parse_endpoint("cluster:in", c)
    route, notes = choose(rds, here, c)
    assert route.name == "sftp" and "Globus collection ids" in notes[0]
    route, _ = choose(parse_endpoint("https://example.org/model.bin", c), here, c)
    assert route.name == "in_pod_download"
    with pytest.raises(MoveRefused, match="no route here") as exc:
        choose(parse_endpoint(f"local:{site}", c), here, c)
    assert exc.value.fix and "remote store" in exc.value.fix


# Manifests


def test_a_manifest_here_matches_one_built_by_the_job_script(tmp_path: Path) -> None:
    root = fill(tmp_path / "d")
    (root / "link").symlink_to(root / "a.txt")
    (root / ".DS_Store").write_text("x")
    here = build(root)
    assert sorted(here.files) == sorted(DATA) and here.skipped == 1 and here.complete
    assert here.files["a.txt"] == (6, hashlib.sha256(b"alpha\n").hexdigest())
    job = subprocess.run(
        [sys.executable, "-", str(root)], input=builder_source(), text=True, capture_output=True
    )
    there = parse(job.stdout, expect_end=True)
    assert there.files == here.files and there.digest() == here.digest()
    # the builder keeps to Python 3.9: it runs inside researchers' images
    ast.parse(builder_source(), feature_version=(3, 9))
    assert "datetime.UTC" not in builder_source()


def test_compare_names_what_differs(tmp_path: Path) -> None:
    source = build(fill(tmp_path / "src"))
    copy = fill(tmp_path / "dst", {**DATA, "a.txt": "ALPHA\n", "extra.log": "x"})
    (copy / "sub" / "b.bin").write_text("short")
    (copy / "sub" / "deeper" / "c.csv").unlink()
    c = compare(source, build(copy))
    assert not c.ok and c.hash == ["a.txt"] and c.size == ["sub/b.bin"]
    assert c.missing == ["sub/deeper/c.csv"] and c.unexpected == ["extra.log"]
    assert c.words() == "1 missing, 1 with another size, 1 with other contents of 3 files"
    same = compare(source, build(fill(tmp_path / "ok")))
    assert same.ok and same.digest == source.digest()


def test_manifests_from_the_onboarding_guide_are_read() -> None:
    text = (
        "# manifest v1\n# root: /x\n# created: 2026-10-14T00:00:00Z\n# hash: none\n"
        "a.txt\t6\t-\nsub/b\t400\t-\n"
    )
    found = parse(text)
    assert not found.hashed and found.complete and found.bytes == 406
    cut = parse(text, expect_end=True)
    assert not cut.complete
    assert compare(found, Manifest(files=found.files, hashed=False)).mode == "size"


# sftp from RDS, typed by the researcher


def test_sftp_from_rds_planned_approved_and_checked(site: Path) -> None:
    src = fill(site / "rds" / "PRJ-x" / "data")
    manifest = site / "data.manifest"
    code, out = run("move", "manifest", str(src), "-o", str(manifest))
    assert code == 0 and "3 files" in out
    with Store() as store:
        c = ctx(store)
        t = m.plan(
            c, f"rds:{src}", "cluster:incoming/data", manifest_file=str(manifest), user="jdoe"
        )
        assert t["state"] == "planned" and t["route"] == "sftp"
        p = t["plan"]
        assert p["files"] == 3 and p["bytes"] == sum(len(v) for v in DATA.values())
        commands = [s["command"] for s in p["steps"] if s["command"]]
        assert commands[0] == f"mkdir -p {site}/work/incoming/data && cd {site}/work/incoming/data"
        assert commands[1] == f"sftp -r jdoe@rds.example.org:{src} ."
        assert "reget -r" in commands[2]
        assert all(s["who"] == "you" for s in p["steps"])
        assert "data-transfer-workspace" in p["steps"][0]["where"]
        with pytest.raises(ActionRefused, match="start it first"):
            m.check(c, t["id"])

        out_ = m.start(c, t["id"], "the cohort for the next run")
        assert (
            out_.status == "waiting"
            and out_.approve == f"hpcnav approve {out_.request_id} --gpus 0 --gpu-hours 0"
        )
        assert store.transfer(t["id"])["state"] == "waiting"  # type: ignore[index]
        done = actions.approve(c, out_.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)
        assert "is yours to run now" in done.summary
        assert store.transfer(t["id"])["state"] == "started"  # type: ignore[index]

        fill(site / "work" / "incoming" / "data")  # the researcher ran sftp
        checked = m.check(c, t["id"])  # lists the copy in a check job, compares
        assert checked["state"] == "done" and checked["result"]["ok"]
        assert checked["result"]["digest"] == checked["result"]["source_digest"]
        [done_ev] = store.events(kind="transfer.done")
        assert done_ev.payload["checksum"] == "match" and done_ev.payload["files_done"] == 3


def test_a_bad_copy_fails_its_check_and_raises_an_alert(site: Path) -> None:
    src = fill(site / "rds" / "PRJ-x" / "data")
    with Store() as store:
        c = ctx(store)
        manifest = site / "m"
        manifest.write_text(build(src).to_text())
        t = m.plan(c, f"rds:{src}", "cluster:incoming", manifest_file=str(manifest))
        out = m.start(c, t["id"], "copy")
        actions.approve(c, out.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)
        fill(site / "work" / "incoming", {"a.txt": "alpha\n"})
        checked = m.check(c, t["id"])
        assert checked["state"] == "failed" and checked["result"]["missing"] == [
            "sub/b.bin",
            "sub/deeper/c.csv",
        ]
        opened, _ = alerts.update(SiteView(cfg(), store, open_adapter))
        [bad] = [a for a in opened if a["rule"] == "transfer_failed"]
        assert bad["subject"] == str(t["id"]) and "checksums don't match" in bad["title"]


def test_without_a_manifest_the_check_says_how_to_make_one(site: Path) -> None:
    src = fill(site / "rds" / "PRJ-x" / "data")
    with Store() as store:
        c = ctx(store)
        t = m.plan(c, f"rds:{src}", "cluster:incoming")
        assert t["plan"]["files"] is None and "hpcnav move manifest" in t["plan"]["notes"][-2]
        out = m.start(c, t["id"], "copy")
        actions.approve(c, out.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)
        with pytest.raises(ActionRefused, match="no manifest of its source") as exc:
            m.check(c, t["id"])
        assert exc.value.fix and "--manifest" in exc.value.fix


def test_a_declined_transfer_stays_unsent(site: Path) -> None:
    src = fill(site / "rds" / "PRJ-x" / "data")
    with Store() as store:
        c = ctx(store)
        t = m.plan(c, f"rds:{src}", "cluster:incoming")
        out = m.start(c, t["id"], "copy")
        actions.decline(c, out.request_id or 0)
        assert store.transfer(t["id"])["state"] == "declined"  # type: ignore[index]
        with pytest.raises(ActionRefused, match="declined, not planned"):
            m.start(c, t["id"], "again")


def test_from_the_cluster_back_to_rds_builds_the_manifest_there(site: Path) -> None:
    fill(site / "work" / "results")
    with Store() as store:
        c = ctx(store)
        t = m.plan(c, "cluster:results", f"rds:{site}/rds/PRJ-x/out", user="jdoe")
        assert t["plan"]["files"] == 3  # listed by a check job on the cluster's side
        put = t["plan"]["steps"][0]["command"]
        assert put == f"sftp jdoe@rds.example.org <<< 'put -r {site}/work/results {site}/rds/PRJ-x'"
        out = m.start(c, t["id"], "results home")
        actions.approve(c, out.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)
        with pytest.raises(ActionRefused, match="can't be read from here"):
            m.check(c, t["id"])
        fill(site / "rds" / "PRJ-x" / "out")  # RDS mounted on this computer
        assert m.check(c, t["id"], at=str(site / "rds" / "PRJ-x" / "out"))["state"] == "done"


# Downloads in a free CPU job


@pytest.fixture
def curl(site: Path) -> Path:
    """A fake curl on the fake cluster's PATH: copies the file named by the URL's last part
    from a "server" folder."""
    server = site / "server"
    server.mkdir()
    shim = site / "bin" / "curl"
    shim.write_text(
        "#!/bin/sh\n"
        'out=""; url=""\n'
        'while [ $# -gt 0 ]; do case "$1" in\n'
        "  -o) out=$2; shift 2;; -*) shift;; *) url=$1; shift;;\n"
        "esac; done\n"
        f'cp "{server}/$(basename "$url")" "$out"\n'
    )
    shim.chmod(0o755)
    return server


def test_a_download_is_checked_against_its_sha256(site: Path, curl: Path) -> None:
    body = b"weights" * 1000
    (curl / "model.bin").write_bytes(body)
    good = hashlib.sha256(body).hexdigest()
    with Store() as store:
        c = ctx(store)
        with pytest.raises(ActionRefused, match="publisher's sha256"):
            m.plan(c, "https://example.org/files/model.bin", "cluster:models/")
        t = m.plan(c, "https://example.org/files/model.bin", "cluster:models/", sha256=good.upper())
        assert (
            t["route"] == "in_pod_download"
            and t["plan"]["target"] == f"{site}/work/models/model.bin"
        )
        assert t["plan"]["steps"][0]["who"] == "hpcnav"
        out = m.start(c, t["id"], "the base model")
        done = actions.approve(c, out.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)
        assert "checked its sha256" in done.summary
        assert (site / "work" / "models" / "model.bin").read_bytes() == body
        row = store.transfer(t["id"])
        assert row and row["state"] == "done" and row["result"]["checksum"] == "match"

        # an existing file is never replaced
        again = m.plan(c, "https://example.org/files/model.bin", "cluster:models/", sha256=good)
        out = m.start(c, again["id"], "again")
        with pytest.raises(ActionRefused, match="already there"):
            actions.approve(c, out.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)

        # a wrong checksum keeps the file aside, deleting nothing
        bad = m.plan(c, "https://example.org/files/model.bin", "cluster:other/", sha256="0" * 64)
        out = m.start(c, bad["id"], "wrong sum")
        res = actions.approve(c, out.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)
        assert "doesn't match" in res.summary
        assert (site / "work" / "other" / "model.bin.mismatch").read_bytes() == body
        assert not (site / "work" / "other" / "model.bin").exists()
        assert store.transfer(bad["id"])["state"] == "failed"  # type: ignore[index]


# Queued behind a job


def end_job(site: Path, job_id: str, state: str = "COMPLETED") -> None:
    st = slurm_stub.load(site / "state")
    job = st["jobs"][job_id]
    job["state"], job["end"] = state, slurm_stub.now(st)
    slurm_stub.save(site / "state", st)


def queued_download(site: Path, curl: Path, store: Store) -> tuple[Any, int]:
    (curl / "model.bin").write_bytes(b"weights")
    good = hashlib.sha256(b"weights").hexdigest()
    c = ctx(store)
    t = m.plan(c, "https://example.org/files/model.bin", "cluster:models/", sha256=good)
    out = m.start(c, t["id"], "after training", after="esm2-finetune")
    assert out.status == "waiting" and "once esm2-finetune finishes" in out.summary
    assert any("starts by itself when esm2-finetune finishes" in w for w in out.why)
    done = actions.approve(c, out.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)
    assert "starts when esm2-finetune finishes" in done.summary
    return c, int(t["id"])


def test_a_transfer_queued_behind_a_job_starts_when_it_finishes(site: Path, curl: Path) -> None:
    with Store() as store:
        c, tid = queued_download(site, curl, store)
        assert store.transfer(tid)["state"] == "queued"  # type: ignore[index]
        assert m.run_queued(c) == []  # still running: nothing happens
        assert not (site / "work/models/model.bin").exists()
        end_job(site, "1001")
        [started] = m.run_queued(c)  # as approved, without asking again
        assert "checked its sha256" in started.summary
        assert (site / "work/models/model.bin").read_bytes() == b"weights"
        assert store.transfer(tid)["state"] == "done"  # type: ignore[index]
        assert m.run_queued(c) == []


def test_the_collector_starts_a_queued_transfer(site: Path, curl: Path) -> None:
    from hpcnav.collector.live import Live
    from hpcnav.collector.loop import Collector

    with Store() as store:
        _, tid = queued_download(site, curl, store)
    end_job(site, "1001")
    Collector(Live(open_adapter)).tick("demo")
    with Store() as store:
        assert store.transfer(tid)["state"] == "done"  # type: ignore[index]


def test_a_queued_transfer_is_put_back_if_its_job_fails(site: Path, curl: Path) -> None:
    with Store() as store:
        c, tid = queued_download(site, curl, store)
        end_job(site, "1001", "FAILED")
        [back] = m.run_queued(c)
        assert "planned again" in back.summary
        row = store.transfer(tid)
        assert row and row["state"] == "planned" and "after" not in row["plan"]
        assert "not started" in row["result"]["words"]
        assert not (site / "work/models/model.bin").exists()
        opened, _ = alerts.update(SiteView(cfg(), store, open_adapter))
        [a] = [a for a in opened if a["rule"] == "transfer_failed"]
        assert a["title"].startswith(f"Transfer {tid} was not started: esm2-finetune")


def test_a_queued_transfer_waits_while_the_cluster_cant_be_read(
    site: Path, curl: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hpcnav.adapters.base import AdapterError
    from hpcnav.queries import SiteView as View

    with Store() as store:
        c, tid = queued_download(site, curl, store)

        def down(self: Any) -> Any:
            raise AdapterError("the VPN is down")

        monkeypatch.setattr(View, "refresh", down)
        with pytest.raises(AdapterError):
            m.run_queued(c)
        assert store.transfer(tid)["state"] == "queued"  # type: ignore[index]


def test_a_queued_sftp_copy_becomes_the_researcher_s_with_an_alert(site: Path) -> None:
    src = fill(site / "rds" / "PRJ-x" / "data")
    with Store() as store:
        c = ctx(store)
        t = m.plan(c, f"rds:{src}", "cluster:incoming", user="jdoe")
        out = m.start(c, t["id"], "after the run", after="1001")
        actions.approve(c, out.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)
        end_job(site, "1001")
        [ready] = m.run_queued(c)
        assert "esm2-finetune has finished" in ready.summary and "yours to run" in ready.summary
        assert store.transfer(t["id"])["state"] == "started"  # type: ignore[index]
        opened, _ = alerts.update(SiteView(cfg(), store, open_adapter))
        [a] = [a for a in opened if a["rule"] == "transfer_ready"]
        assert a["link"] == "/data" and "esm2-finetune finished" in a["title"]


def test_start_after_refuses_an_ended_job_and_cancel_unqueues(site: Path, curl: Path) -> None:
    with Store() as store:
        c, tid = queued_download(site, curl, store)
        assert "no longer queued" in m.cancel(c, tid, "not needed").summary
        row = store.transfer(tid)
        assert row and row["state"] == "planned" and "after" not in row["plan"]
        with pytest.raises(ActionRefused, match="not queued"):
            m.cancel(c, tid, "again")
        with pytest.raises(ActionRefused, match="has already finished"):
            m.start(c, tid, "x", after="dorado-basecall")  # 1003: completed
        with pytest.raises(ActionRefused, match="will never finish"):
            m.start(c, tid, "x", after="test-run")  # 1004: failed
        assert store.transfer(tid)["state"] == "planned"  # type: ignore[index]


def test_move_start_after_on_the_command_line(site: Path, curl: Path) -> None:
    (curl / "model.bin").write_bytes(b"w")
    good = hashlib.sha256(b"w").hexdigest()
    url = "https://example.org/files/model.bin"
    code, out = run("move", "plan", url, "cluster:m/", "--sha256", good, "--json")
    tid = str(out["data"]["id"])
    code, out = run("move", "start", tid, "--after", "esm2-finetune", "--reason", "x", "--json")
    assert code == 3 and "once esm2-finetune finishes" in out["data"]["summary"]
    code, out = run("move", "list", "--json")
    assert out["data"][0]["plan"]["after"]["name"] == "esm2-finetune"


# Space and the commands


def test_space_by_folder(site: Path) -> None:
    fill(site / "work" / "big", {"f": "x" * 50_000})
    fill(site / "work" / "small", {"f": "x"})
    code, out = run("space", "--refresh", "--json")
    assert code == 0, out
    data = out["data"]
    assert data["root"] == f"{site}/work" and data["free_bytes"] and data["total_bytes"]
    paths = [f["path"] for f in data["folders"]]
    assert paths[0] == "" and paths.index("big") < paths.index("small")
    code, cached = run("space", "--json")
    assert cached["data"]["measured_at"] == data["measured_at"]


def test_move_commands(site: Path) -> None:
    src = fill(site / "rds" / "PRJ-x" / "data")
    code, text = run("move", "plan", f"rds:{src}", "cluster:incoming", "--user", "jdoe")
    assert code == 0 and "Nothing was sent" in text and "sftp -r jdoe@rds.example.org" in text
    code, out = run("move", "list", "--json")
    [t] = out["data"]
    code, out = run("move", "start", str(t["id"]), "--reason", "copy", "--json")
    assert code == 3 and out["waiting"]
    code, text = run("move", "start", str(t["id"]))
    assert code == 2 and "Missing option '--reason'" in text
    with Store() as store:
        commands = [e.payload["command"] for e in store.events(kind="agent.action")]
    assert "hpcnav move plan" in commands and "hpcnav move start" in commands


# The data view in the dashboard


def test_data_view_check_and_measure_in_the_api(site: Path) -> None:
    from fastapi.testclient import TestClient
    from hpcnav.queries import save_prefs
    from hpcnav.server import create_app

    src = fill(site / "rds" / "PRJ-x" / "data")
    with Store() as store:
        c = ctx(store)
        manifest = site / "m"
        manifest.write_text(build(src).to_text())
        t = m.plan(c, f"rds:{src}", "cluster:incoming", manifest_file=str(manifest))
        out = m.start(c, t["id"], "copy")
        actions.approve(c, out.request_id or 0, gpus=0, gpu_hours=0, confirm=always_yes)
    fill(site / "work" / "incoming")
    headers = {"x-hpcnav-csrf": "t"}
    app = create_app(csrf_token="t", static_dir=site / "no-pages")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        body = client.get("/api/data").json()
        [row] = body["transfers"]
        assert row["state"] == "started" and row["can_check"] and row["checksum"] is None
        assert row["steps"][1]["command"].startswith("sftp -r ")
        [room] = body["space"]
        assert room["measured_at"] is None and room["can_measure"]
        r = client.post(f"/api/transfers/{t['id']}/check", headers=headers)
        assert r.status_code == 200 and r.json()["checksum"] == "match"
        assert r.json()["words"] == "all 3 files match by checksums"
        r = client.post("/api/space", params={"site": "demo"}, headers=headers)
        assert r.status_code == 200 and r.json()["folders"][0]["path"] == ""
        assert client.post("/api/transfers/99/check", headers=headers).status_code == 404
        with Store() as store:
            save_prefs(store, restricted=True)
        hidden = client.get("/api/data").json()
        assert "PRJ-x" not in json.dumps(hidden) and hidden["transfers"][0]["src"] == "rds:<file>"


def test_a_remote_without_its_host_says_to_fill_it_in(site: Path) -> None:
    c = cfg()
    c.transfer.remotes["rds"].host = None
    with pytest.raises(MoveRefused, match="doesn't say rds's host") as exc:
        parse_endpoint(f"rds:{site}/rds/PRJ-x/data", c)
    assert exc.value.fix and "transfer.remotes.rds.host" in exc.value.fix

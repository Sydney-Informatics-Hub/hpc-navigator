"""The dashboard API (WP1.7) against the fake cluster: what it shows, that it agrees with the
read commands, and that only this machine's pages can write to it."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from hpcnav.cli import cli
from hpcnav.events import new
from hpcnav.server import create_app
from hpcnav.store import Store

from tests.conftest import REPO
from tests.test_read_commands import fake_site, in_job_events, run

__all__ = ["fake_site"]  # a fixture, used by name below

TOKEN = "test-token"


@pytest.fixture
def client(fake_site: Path, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(csrf_token=TOKEN, static_dir=tmp_path / "no-pages", stream_max_s=0.3)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c


def write(c: TestClient, method: str, url: str, **kw: Any) -> Any:
    return c.request(method, url, headers={"x-hpcnav-csrf": TOKEN}, **kw)


# Security


def test_session_gives_the_token_and_sets_strict_headers(client: TestClient) -> None:
    r = client.get("/api/session")
    assert r.status_code == 200
    body = r.json()
    assert body["csrf_token"] == TOKEN and body["multi_site"] is False
    assert [s["site"] for s in body["sites"]] == ["demo"] and body["sites"][0]["trust"] == "draft"
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_only_loopback_host_names_are_served(fake_site: Path) -> None:
    app = create_app(csrf_token=TOKEN)
    with TestClient(app, base_url="http://attacker.example:8765") as c:
        r = c.get("/api/session")  # DNS rebinding: an outside name pointed at 127.0.0.1
    assert r.status_code == 421 and "127.0.0.1" in r.json()["error"]
    with TestClient(app, base_url="http://localhost:8765") as c:
        assert c.get("/api/session").status_code == 200


def test_cross_site_requests_are_refused(client: TestClient) -> None:
    r = client.get("/api/home", headers={"sec-fetch-site": "cross-site"})
    assert r.status_code == 403


def test_writes_need_the_token_and_this_origin(client: TestClient) -> None:
    assert client.put("/api/settings", json={"advice": False}).status_code == 403
    r = client.put("/api/settings", json={"advice": False}, headers={"x-hpcnav-csrf": "wrong"})
    assert r.status_code == 403 and "CSRF" in r.json()["error"]
    r = client.put(
        "/api/settings",
        json={"advice": False},
        headers={"x-hpcnav-csrf": TOKEN, "origin": "https://attacker.example"},
    )
    assert r.status_code == 403
    r = client.put(
        "/api/settings",
        json={"advice": False},
        headers={"x-hpcnav-csrf": TOKEN, "origin": "http://localhost:5173"},
    )
    assert r.status_code == 200 and r.json()["advice"] is False


def test_unknown_settings_are_refused(client: TestClient) -> None:
    r = write(client, "PUT", "/api/settings", json={"approve_everything": True})
    assert r.status_code == 422


# What it shows


def test_home_puts_what_needs_attention_first(client: TestClient) -> None:
    home = client.get("/api/home").json()
    kinds = [i["kind"] for i in home["attention"]]
    assert {"stuck_starting", "crash_loop", "failed"} <= set(kinds)
    stakes = [i["gpu_hours_at_stake"] for i in home["attention"]]
    assert stakes == sorted(stakes, reverse=True) and len(stakes) <= 5
    [strip] = home["sites"]
    assert strip["freshness"]["ok"] is True and strip["trust"] == "draft"
    assert strip["next_maintenance"]["text"] == "Driver update"
    assert home["week"][0]["jobs"] >= 1 and home["allocation"][0]["allocation"] == 100
    assert {j["name"] for j in home["jobs"]} >= {"esm2-finetune", "stuck-start"}


def test_page_and_json_never_disagree(client: TestClient) -> None:
    in_job_events()
    api = {j["name"]: j for j in client.get("/api/jobs", params={"all": True}).json()["jobs"]}
    _, out = run("jobs", "--all", "--json")
    cli_jobs = {j["name"]: j for j in out["data"][0]["jobs"]}
    assert api.keys() == cli_jobs.keys()
    same = ("state", "plain", "next_step", "progress", "checkpoint", "verdict", "record", "guard")
    for name, job in api.items():
        assert _set({k: job[k] for k in same}) == _set({k: cli_jobs[name][k] for k in same}), name


def _set(d: Any) -> Any:
    """Without nulls: the API spells out absent fields as null, the CLI leaves them out."""
    if isinstance(d, dict):
        return {k: _set(v) for k, v in d.items() if v is not None}
    return d


def test_advice_off_hides_verdicts_in_both(client: TestClient) -> None:
    in_job_events()
    run("verdict", "esm2-finetune")  # stores a verdict
    detail = client.get("/api/jobs/demo/esm2-finetune").json()
    assert detail["assessment"]["verdict"]["verdict"] == "working_well"
    assert write(client, "PUT", "/api/settings", json={"advice": False}).status_code == 200
    detail = client.get("/api/jobs/demo/esm2-finetune").json()
    assert detail["assessment"] == {
        "verdict": None,
        "reason": "Advice is off (record-only mode)",
        "hidden": True,
    }
    assert detail["job"]["verdict"] is None
    assert all(t["kind"] != "job.verdict" for t in detail["timeline"])
    _, out = run("jobs", "--json")
    assert all(j["verdict"] is None for j in out["data"][0]["jobs"])
    _, text = run("status", "esm2-finetune")
    assert "Efficiency" not in text
    _, out = run("verdict", "esm2-finetune", "--json")
    assert out["data"][0]["verdict"] is None and "record-only" in out["data"][0]["reason"]
    with Store() as s:  # still recorded, for the pilot's measures
        assert len(s.events(kind="job.verdict")) == 2


def test_job_detail_brings_everything_together(client: TestClient) -> None:
    in_job_events()
    d = client.get("/api/jobs/demo/esm2-finetune").json()
    assert d["job"]["state"] == "running" and d["job"]["progress"]["done"] == 31
    assert d["checkpoints"][0]["path"] == "ckpt/step_00000300.ckpt"
    assert len(d["metrics"]) == 15 and d["metrics"][0]["gpu_util_pct"] == 96.0
    texts = [t["text"] for t in d["timeline"]]
    assert texts[0] == "Submitted" and "Started" in texts
    assert any(t.startswith("checkpoint saved") for t in texts)
    assert "commit 0123456789ab" in d["methods"]["paragraph"]
    assert d["maintenance"]["safe"] is True and d["can_check_now"] is True
    assert d["submitted_by"] == "jdoe@example.org"
    # by id as well as by name
    assert client.get("/api/jobs/demo/1001").json()["job"]["name"] == "esm2-finetune"


def test_project_usage_on_status_and_home(fake_site: Path, tmp_path: Path) -> None:
    from hpcnav.adapters.fake import slurm_stub

    def limit(n: int) -> None:
        state = slurm_stub.load(fake_site)
        state["gpu_limits"] = {"demo-lab": n}
        slurm_stub.save(fake_site, state)

    limit(4)
    app = create_app(csrf_token=TOKEN, static_dir=tmp_path / "no-pages")
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        usage = c.get("/api/status").json()["sites"][0]["project_usage"]
        [u] = usage["projects"]
        assert (u["project"], u["gpu_quota"], u["gpu_in_use"]) == ("demo-lab", 4, 3)
        assert usage["read_at"] and usage["error"] is None
        assert c.get("/api/home").json()["sites"][0]["project_usage"]["projects"] == [u]
        limit(8)  # read at most every 5 minutes: not seen at once
        again = c.get("/api/status").json()["sites"][0]["project_usage"]
        assert again["projects"][0]["gpu_quota"] == 4


def test_a_timeline_says_each_thing_once(client: TestClient) -> None:
    client.get("/api/jobs")  # the first look records each job's state as an event
    texts = [t["text"] for t in client.get("/api/jobs/demo/1004").json()["timeline"]]
    assert texts == ["Submitted", "Started", "Stopped with an error: exit code 1"]
    texts = [t["text"] for t in client.get("/api/jobs/demo/1002").json()["timeline"]]
    assert texts.count("Waiting for an H200: none is free right now") == 1


def test_restricted_mode_hides_file_names(client: TestClient) -> None:
    in_job_events()
    write(client, "PUT", "/api/settings", json={"restricted": True})
    d = client.get("/api/jobs/demo/esm2-finetune").json()
    raw = json.dumps(d)
    assert "step_00000300" not in raw and "<file>" in d["checkpoints"][0]["path"]
    assert d["job"]["name"] == "esm2-finetune"


def test_logs_are_untrusted_and_explained(client: TestClient, fake_site: Path) -> None:
    with (fake_site / "logs" / "1004.out").open("a") as fh:
        fh.write("RuntimeError: CUDA out of memory. Tried to allocate 2 GiB\n")
    r = client.get("/api/jobs/demo/test-run/logs", params={"tail": 50})
    assert r.status_code == 200
    log = r.json()
    assert log["untrusted"] is True and "CUDA out of memory" in log["text"]
    assert [e["id"] for e in log["known_errors"]] == ["cuda-out-of-memory"]


def test_check_now_samples_a_running_job(client: TestClient) -> None:
    r = write(client, "POST", "/api/jobs/demo/esm2-finetune/check-now")
    assert r.status_code == 200, r.text
    assert r.json()["sample"]["gpu_util_pct"] == 34
    with Store() as s:
        [sample] = s.events(kind="job.metrics")
    assert sample.payload["origin"] and sample.subject and sample.subject.name == "esm2-finetune"
    r = write(client, "POST", "/api/jobs/demo/dorado-basecall/check-now")
    assert r.status_code == 409 and "running" in r.json()["error"]
    assert client.post("/api/jobs/demo/esm2-finetune/check-now").status_code == 403


def test_unknown_site_and_job_are_plain_404s(client: TestClient) -> None:
    r = client.get("/api/jobs/nowhere/1")
    assert r.status_code == 404 and r.json()["fix"] == "hpcnav site add nowhere"
    r = client.get("/api/jobs/demo/no-such-job")
    assert r.status_code == 404 and "no-such-job" in r.json()["error"]


def test_status_doctor_and_report(client: TestClient) -> None:
    st = client.get("/api/status").json()["sites"][0]
    assert st["notices"][0]["text"] == "Driver update" and st["freshness"]["ok"] is True
    assert st["typical_wait"]["jobs"] >= 3 and st["typical_wait"]["median_s"] > 0
    assert client.get("/api/doctor").json()["sites"][0]["checks"] == []
    ran = write(client, "POST", "/api/doctor/run").json()["sites"][0]
    assert ran["worst"] in ("pass", "warn") and ran["checked_at"]
    assert {c["check"] for c in ran["checks"]} >= {"trust", "access"}
    assert client.get("/api/doctor").json()["sites"][0] == ran
    csv = client.get("/api/report/gpu-hours.csv")
    assert csv.headers["content-type"].startswith("text/csv")
    assert csv.text.splitlines()[0] == "site,project,month,jobs,gpu_hours,gpu_hours_whole"


def test_stream_sends_new_events_and_freshness(client: TestClient) -> None:
    with Store() as s:
        s.add(
            new(
                "site.notice", site="demo", source="test", payload={"type": "info", "text": "Hello"}
            )
        )
    with client.stream("GET", "/api/stream", headers={"last-event-id": "0"}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    blocks = [b for b in body.split("\n\n") if b.strip()]
    kinds = [
        line.split(": ", 1)[1] for b in blocks for line in b.splitlines() if line[:6] == "event:"
    ]
    assert "freshness" in kinds and "event" in kinds
    notice = next(b for b in blocks if '"site.notice"' in b)
    assert notice.startswith("id: ")


# The pages


def test_pages_are_served_with_their_own_routes(fake_site: Path, tmp_path: Path) -> None:
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("<!doctype html><title>HPC Navigator</title>")
    (web / "assets" / "app.js").write_text("console.log(1)")
    with TestClient(create_app(static_dir=web), base_url="http://127.0.0.1") as c:
        assert "HPC Navigator" in c.get("/jobs/demo/1001").text
        assert c.get("/assets/app.js").text == "console.log(1)"
        assert c.get("/api/nothing-here").status_code == 404
        assert c.get("/../../etc/passwd").text.startswith("<!doctype html>")


def test_without_built_pages_it_says_how_to_build_them(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200 and "npm run build" in r.text


def test_serve_listens_on_this_machine_only() -> None:
    r = CliRunner().invoke(cli, ["serve", "--host", "0.0.0.0"])
    assert r.exit_code == 2 and "this machine only" in r.output


def test_openapi_schema_is_committed_and_current() -> None:
    committed = (REPO / "schema" / "api" / "openapi.json").read_text()
    current = json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n"
    assert committed == current, "run: uv run python tools/export_openapi.py"


def test_web_client_is_generated_from_the_schema() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen", REPO / "tools" / "gen_web_client.py")
    assert spec and spec.loader
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    schema = json.loads((REPO / "schema" / "api" / "openapi.json").read_text())
    committed = (REPO / "web" / "src" / "api" / "generated.ts").read_text()
    assert committed == gen.render(schema), "run: uv run python tools/gen_web_client.py"


def test_the_web_tests_fixtures_still_fit_the_api() -> None:
    """The web unit tests read answers recorded from the demo cluster; a changed model must be
    recorded again, or the pages are tested against answers the API no longer gives."""
    from hpcnav.server import models as m
    from pydantic import BaseModel

    fixtures = REPO / "web" / "src" / "fixtures"
    shapes: dict[str, type[BaseModel]] = {
        "session": m.Session, "home": m.Home, "jobs": m.JobList, "job-esm2": m.JobDetail,
        "job-test-run": m.JobDetail, "job-waiting": m.JobDetail, "logs-test-run": m.LogTail,
        "status": m.Status, "settings": m.Settings, "doctor": m.Doctor,
        "activity": m.Activity, "approvals": m.ApprovalList, "alerts": m.AlertList,
        "data": m.Data,
    }  # fmt: skip
    recorded = {p.stem for p in fixtures.glob("*.json")} - {"recorded"}
    assert recorded == set(shapes), "a fixture without a model to check it against, or one missing"
    for name, model in shapes.items():
        data = json.loads((fixtures / f"{name}.json").read_text())
        dumped = model.model_validate(data).model_dump(mode="json")
        assert _keys(dumped) == _keys(data), (
            f"{name}.json: run uv run python tools/demo_site.py record web/src/fixtures"
        )


def _keys(d: Any) -> Any:
    if isinstance(d, dict):
        return {k: _keys(v) for k, v in d.items()}
    if isinstance(d, list):
        return [_keys(v) for v in d[:1]]
    return None

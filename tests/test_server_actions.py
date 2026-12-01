"""The dashboard's side of WP2.2: waiting requests on the home view, Approve (behind the system
dialog) and Decline, the agent activity view, and "stop everything my agent started"."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hpcnav import actions
from hpcnav.actions import ActionRefused
from hpcnav.agents import AgentInfo
from hpcnav.events import new
from hpcnav.server import create_app
from hpcnav.store import Store

from tests.test_actions import ctx, sbatch_calls, site, spec, stub_jobs
from tests.test_read_commands import fake_site

__all__ = ["fake_site", "site"]  # fixtures, used by name below

TOKEN = "test-token"
SHOWN: list[str] = []


def dialog(text: str) -> Any:
    SHOWN.append(text)
    return "dashboard"


@pytest.fixture
def client(site: Path, tmp_path: Path) -> Iterator[TestClient]:
    SHOWN.clear()
    app = create_app(csrf_token=TOKEN, static_dir=tmp_path / "no-pages", confirm=dialog)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c


def post(c: TestClient, url: str, **kw: Any) -> Any:
    return c.post(url, headers={"x-hpcnav-csrf": TOKEN}, **kw)


def waiting_request(gpus: int = 2) -> int:
    with Store() as store:
        out = actions.submit(ctx(store), spec(gpu=gpus, expected_hours=3), "full run")
    assert out.request_id
    return out.request_id


def test_home_shows_waiting_requests_and_approve_needs_the_dialog(
    client: TestClient, site: Path
) -> None:
    rid = waiting_request()
    [req] = client.get("/api/home").json()["approvals"]
    assert req["id"] == rid and req["gpus"] == 2 and req["gpu_hours"] == 6
    assert req["agent"] == "test-agent" and req["why"] and req["job"].startswith("train-")
    numbers = {"gpus": 2, "gpu_hours": 6}
    no_token = client.post(f"/api/approvals/{rid}/approve", json=numbers)
    assert no_token.status_code == 403 and SHOWN == []  # a page elsewhere can't even ask
    r = post(client, f"/api/approvals/{rid}/approve", json=numbers)
    assert r.status_code == 200 and r.json()["status"] == "done"
    [shown] = SHOWN
    assert "2 GPUs" in shown and "full run" in shown
    assert len(sbatch_calls(site)) == 1
    assert client.get("/api/home").json()["approvals"] == []
    [done] = client.get("/api/approvals", params={"all": True}).json()["requests"]
    assert done["state"] == "approved" and done["via"] == "dashboard"


def test_approve_refuses_other_numbers_and_a_cancelled_dialog(tmp_path: Path, site: Path) -> None:
    def cancelled(text: str) -> Any:
        raise ActionRefused("not approved: the dialog was cancelled")

    app = create_app(csrf_token=TOKEN, static_dir=tmp_path / "no-pages", confirm=cancelled)
    rid = waiting_request()
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        r = post(c, f"/api/approvals/{rid}/approve", json={"gpus": 4, "gpu_hours": 6})
        assert r.status_code == 409 and "don't match" in r.json()["error"]
        r = post(c, f"/api/approvals/{rid}/approve", json={"gpus": 2, "gpu_hours": 6})
        assert r.status_code == 409 and "cancelled" in r.json()["error"]
        assert [x["id"] for x in c.get("/api/approvals").json()["requests"]] == [rid]
        assert (
            post(c, "/api/approvals/999/approve", json={"gpus": 1, "gpu_hours": 1}).status_code
            == 404
        )
    assert not sbatch_calls(site)


def test_decline_from_the_dashboard(client: TestClient, site: Path) -> None:
    rid = waiting_request()
    r = post(client, f"/api/approvals/{rid}/decline")
    assert r.status_code == 200 and r.json()["summary"].startswith(f"Declined request {rid}")
    assert post(client, f"/api/approvals/{rid}/decline").status_code == 409
    assert SHOWN == [] and not sbatch_calls(site)


def test_activity_view_and_stop_everything_my_agent_started(client: TestClient, site: Path) -> None:
    with Store() as store:
        mine = actions.submit(ctx(store), spec(gpu=0), "agent's sweep")
        actions.submit(ctx(store, AgentInfo(None)), spec(gpu=0), "typed by hand")
    run_by_hand = client.get("/api/jobs").json()  # a read: not on the agent's list
    assert run_by_hand["jobs"]

    body = client.get("/api/activity").json()
    assert body["agents"] == ["test-agent"] and body["sessions"] == ["s1"]
    first = body["actions"][-1]
    assert first["command"] == "hpcnav submit" and first["reason"] == "agent's sweep"
    assert first["status"] == "submitted" and first["estimate_gpu_h"] == 0
    [job] = body["agent_jobs"]
    assert job["job_id"] == mine.job_id and job["agent"] == "test-agent"
    only_people = client.get("/api/activity", params={"agent": "-"}).json()["actions"]
    assert [a["reason"] for a in only_people] == ["typed by hand"]

    jobs = [{"site": "demo", "job_id": mine.job_id}, {"site": "demo", "job_id": "1001"}]
    r = post(client, "/api/agent-jobs/stop", json={"jobs": jobs})
    assert r.status_code == 200
    [stopped] = r.json()["results"]
    assert stopped["job_id"] == mine.job_id and stopped["status"] == "done"
    [refused] = r.json()["errors"]
    assert refused.startswith("1001:") and "agent started" in refused
    assert stub_jobs(site)[mine.job_id or ""]["state"] == "CANCELLED"
    assert stub_jobs(site)["1001"]["state"] == "RUNNING"
    assert client.get("/api/activity").json()["agent_jobs"] == []
    home = client.get("/api/home").json()["agent_actions"]
    assert home[0]["command"] == "hpcnav stop" and home[0]["result"] == "refused"
    assert home[1]["result"] == "done" and home[1]["agent"] is None


def test_one_feed_of_the_agent_and_the_cluster(client: TestClient, site: Path) -> None:
    """The agent's commands, your approvals and the cluster's answers, in one feed."""
    from hpcnav import alerts
    from hpcnav.cluster import open_adapter
    from hpcnav.queries import SiteView
    from hpcnav.site import resolve_sites

    with Store() as store:
        mine = actions.submit(ctx(store), spec(gpu=0), "a quick check")
        rid = waiting_request()
        actions.decline(ctx(store), rid)
        [cfg] = resolve_sites("demo")
        alerts.update(SiteView(cfg, store, open_adapter))
        store.add(
            new(
                "checkpoint.saved",
                site="demo",
                source="hpcnav-job",
                subject={"type": "workload", "name": mine.job or ""},
                payload={"path": "ckpt/step_100.ckpt", "verified": True},
            )
        )
    body = client.get("/api/activity").json()
    feed = body["feed"]
    kinds = {x["kind"] for x in feed}
    assert {"command", "approval", "job", "alert"} <= kinds
    times = [x["time"] for x in feed]
    assert times == sorted(times, reverse=True)
    [submitted] = [x for x in feed if x["text"] == "Ran hpcnav submit: submitted"]
    assert submitted["who"] == "test-agent" and submitted["reason"] == "a quick check"
    [asked] = [x for x in feed if x["text"].startswith(f"Asked for your approval (request {rid})")]
    assert asked["reason"] == "full run" and asked["cost_gpu_h"] == 6
    assert not [x for x in feed if "waited for your approval" in x["text"]]  # said once
    [declined] = [x for x in feed if x["text"].startswith(f"Declined request {rid}")]
    assert declined["who"] == "you" and declined["job"]
    [ckpt] = [x for x in feed if x["text"].startswith("Checkpoint saved")]
    assert ckpt["who"] == "cluster" and ckpt["agent"] == "test-agent"  # the job it started
    assert ckpt["link"] == f"/jobs/demo/{mine.job_id}"
    assert any(x["kind"] == "alert" and x["job"] == "stuck-start" for x in feed)

    by_agent = client.get("/api/activity", params={"agent": "test-agent"}).json()["feed"]
    assert by_agent and all(x["agent"] == "test-agent" for x in by_agent)
    assert any(x["kind"] == "job" for x in by_agent)
    one_job = client.get("/api/activity", params={"job": "crashy"}).json()["feed"]
    assert one_job and all(x["job"] == "crashy" for x in one_job)
    assert "crashy" in body["jobs"] and body["agents"] == ["test-agent"]

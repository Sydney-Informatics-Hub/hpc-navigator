"""Alerts (WP2.4): one per problem, opened once it has lasted long enough, closed when it clears,
with the researcher's rules, browser notifications and quiet hours."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from hpcnav import actions, alerts
from hpcnav.alerts import AlertPrefs, Candidate
from hpcnav.cluster import open_adapter
from hpcnav.events import new
from hpcnav.queries import SiteView
from hpcnav.server import create_app
from hpcnav.site import resolve_sites
from hpcnav.store import Store

from tests.test_actions import ctx, site, spec
from tests.test_read_commands import fake_site, run

__all__ = ["fake_site", "site"]  # fixtures, used by name below

TOKEN = "test-token"


def view(store: Store, now: datetime | None = None) -> SiteView:
    [cfg] = resolve_sites("demo")
    if now is None:
        return SiteView(cfg, store, open_adapter)
    return SiteView(cfg, store, open_adapter, lambda: now)


def sent(store: Store, channel: str = "in-app") -> list[str]:
    return [
        str(e.payload["rule"])
        for e in store.events(kind="alert.sent")
        if e.payload["channel"] == channel
    ]


def test_quiet_hours_wrap_past_midnight() -> None:
    p = AlertPrefs(quiet_from="22:00", quiet_to="07:00")
    local = datetime.now().astimezone().tzinfo

    def at(h: int) -> datetime:
        return datetime(2026, 10, 23, h, 30, tzinfo=local)

    assert p.quiet(at(23)) and p.quiet(at(3)) and not p.quiet(at(12))
    assert AlertPrefs(quiet_from="09:00", quiet_to="17:00").quiet(at(12))
    assert not AlertPrefs().quiet(at(3))


def test_one_alert_per_problem_with_one_message(site: Path) -> None:
    with Store() as store:
        opened, _ = alerts.update(view(store))
        rules = {(r["rule"], r["subject"]) for r in opened}
        assert ("stuck_start", "1005") in rules
        assert ("crash_loop", "1006") in rules  # its second restart
        assert ("job_ended", "1004") in rules and ("job_ended", "1003") in rules
        assert ("guard", "1001") not in rules
        again, closed = alerts.update(view(store))
        assert again == [] and closed == []
        assert sorted(sent(store)) == sorted(r for r, _ in rules)
        failed = next(r for r in opened if r["subject"] == "1004")
        assert failed["severity"] == "bad" and failed["link"] == "/jobs/demo/1004"


def test_an_alert_closes_when_its_problem_clears(site: Path) -> None:
    with Store() as store:
        alerts.update(view(store))
        scancel = Path(str(site).replace("/state", "/bin")) / "scancel"
        subprocess.run([str(scancel), "1005"], check=True)
        _, closed = alerts.update(view(store))
        assert [(r["rule"], r["subject"]) for r in closed] == [("stuck_start", "1005")]
        assert not [r for r in store.alerts(open_only=True) if r["subject"] == "1005"]
        assert len([r for r in alerts.shown(store, ["demo"]) if r["closed_at"]]) == 1


def test_waiting_approvals_are_alerts_until_decided(site: Path) -> None:
    with Store() as store:
        out = actions.submit(ctx(store), spec(gpu=2), "full run")
        assert out.request_id
        opened, _ = alerts.update(view(store))
        [waiting] = [r for r in opened if r["rule"] == "approval_waiting"]
        assert waiting["subject"] == f"request:{out.request_id}" and waiting["link"] == "/"
        assert "Waiting for your approval: Submit train-" in waiting["title"]
        actions.decline(ctx(store), out.request_id)
        _, closed = alerts.update(view(store))
        assert [r["rule"] for r in closed] == ["approval_waiting"]


def test_rules_off_browser_notifications_and_quiet_hours(site: Path) -> None:
    now = datetime.now(UTC)
    with Store() as store:
        alerts.save_alert_prefs(store, off=["job_ended"], browser=True)
        opened, _ = alerts.update(view(store))
        assert "job_ended" not in {r["rule"] for r in opened}
        assert set(sent(store, "browser")) == {r["rule"] for r in opened}
        here = now.astimezone()
        alerts.save_alert_prefs(
            store,
            off=[],
            quiet_from=f"{(here - timedelta(hours=1)):%H:%M}",
            quiet_to=f"{(here + timedelta(hours=1)):%H:%M}",
        )
        later, _ = alerts.update(view(store))
        assert {r["rule"] for r in later} == {"job_ended"}
        assert "job_ended" in sent(store) and "job_ended" not in sent(store, "browser")
        with pytest.raises(ValueError, match="unknown alert rules"):
            alerts.save_alert_prefs(store, off=["nope"])
        with pytest.raises(ValueError, match="22:00"):
            alerts.save_alert_prefs(store, quiet_from="late")


def test_an_alert_waits_for_its_rule_s_minimum_age(site: Path) -> None:
    """An idle GPU alerts after 30 minutes of being idle, not on the first idle sample."""
    now = datetime.now(UTC)
    idle = Candidate("gpu_idle", "1001", "esm2-finetune: GPU idle", "warn", "/jobs/demo/1001")
    with Store() as store:
        idle.since = now - timedelta(minutes=10)
        opened, _ = alerts.update(view(store, now), now=now, evaluated=([idle], {"gpu_idle"}))
        assert opened == [] and alerts.shown(store, ["demo"]) == []
        later = now + timedelta(minutes=21)
        opened, _ = alerts.update(view(store, later), now=later, evaluated=([idle], {"gpu_idle"}))
        assert [r["rule"] for r in opened] == ["gpu_idle"]
        # record-only mode raises no efficiency alerts
        from hpcnav.queries import save_prefs

        save_prefs(store, advice=False)
        _, closed = alerts.update(view(store, later), now=later, evaluated=([idle], {"gpu_idle"}))
        assert [r["rule"] for r in closed] == ["gpu_idle"]


def test_the_idle_alert_opens_from_the_wrappers_samples(site: Path) -> None:
    """The bash wrapper's samples (source hpcnav-run) are enough: the collector judges the job
    idle from them and the alert opens once that has held 30 minutes, with no on-demand check."""
    now = datetime.now(UTC)
    subject = {"type": "workload", "name": "esm2-finetune", "pod": "esm2-finetune-0-0"}
    payload = {
        "gpu_util_pct": 0.0,
        "gpu_mem_used_bytes": 17 * 2**30,
        "gpu_mem_total_bytes": 141 * 2**30,
        "gpu_count": 1,
        "window_s": 60,
        "cpu_cores_used": 0.0,
        "cpu_top_pct": [0.2, 0.0],
        "origin": "nvidia-smi",
    }
    with Store() as store:
        store.add_many(
            new(
                "job.metrics",
                site="demo",
                source="hpcnav-run",
                subject=subject,
                time=now - timedelta(minutes=m),
                payload=payload,
            )
            for m in range(20)
        )
        view(store, now).update_verdicts()
        [stored] = store.events(kind="job.verdict", subject_id="1001")
        assert stored.payload["verdict"] == "idle"
        assert stored.payload["evidence"]["processes_from"] == "samples"
        opened, _ = alerts.update(view(store, now), now=now)
        assert "gpu_idle" not in [r["rule"] for r in opened]  # not idle for 30 minutes yet
        later = now + timedelta(minutes=31)
        opened, _ = alerts.update(view(store, later), now=later)
        assert [r["subject"] for r in opened if r["rule"] == "gpu_idle"] == ["1001"]


def test_alerts_command(site: Path) -> None:
    code, out = run("alerts", "--json")
    assert code == 0
    [one] = out["data"]
    assert {r["rule"] for r in one["alerts"]} >= {"stuck_start", "crash_loop", "job_ended"}
    code, text = run("alerts", "--for-chat")
    assert code == 0 and "- stuck-start:" in text


@pytest.fixture
def client(site: Path, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(csrf_token=TOKEN, static_dir=tmp_path / "no-pages")
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c


def test_alerts_and_their_settings_in_the_api(client: TestClient) -> None:
    with Store() as store:
        alerts.update(view(store))
    body = client.get("/api/alerts").json()
    assert body["open"] == len(body["alerts"]) >= 4
    assert {a["rule_name"] for a in body["alerts"]} >= {"A job finished or failed"}
    settings = client.get("/api/settings").json()["alerts"]
    assert all(r["on"] for r in settings["rules"]) and settings["browser"] is False
    headers = {"x-hpcnav-csrf": TOKEN}
    change = {
        "alert_rules_off": ["job_ended"],
        "browser_alerts": True,
        "quiet_from": "22:00",
        "quiet_to": "07:00",
    }
    r = client.put("/api/settings", json=change, headers=headers)
    assert r.status_code == 200
    a = r.json()["alerts"]
    assert a["browser"] and a["quiet_from"] == "22:00"
    assert [x["id"] for x in a["rules"] if not x["on"]] == ["job_ended"]
    r = client.put("/api/settings", json={"alert_rules_off": ["nope"]}, headers=headers)
    assert r.status_code == 422
    r = client.put("/api/settings", json={"quiet_from": ""}, headers=headers)
    assert r.json()["alerts"]["quiet_from"] is None

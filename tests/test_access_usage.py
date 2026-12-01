"""WP2.6's parts in this repository: the access and allocations page in each site pack, `hpcnav
access`, the "round closing soon" alert, and the usage history for allocation applications."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hpcnav import alerts
from hpcnav.cluster import open_adapter
from hpcnav.queries import SiteView, usage_summary
from hpcnav.server import create_app
from hpcnav.site import resolve_sites, site_pack
from hpcnav.site.pack import Access, Round, Source, load_pack
from hpcnav.store import Store

from tests.conftest import REPO
from tests.test_read_commands import fake_site, in_job_events, run

__all__ = ["fake_site"]  # a fixture, used by name below


def test_apollo_access_page_is_sourced_and_has_no_rounds() -> None:
    page = site_pack("apollo").access
    assert page is not None and page.rounds == []
    assert {c.id for c in page.contacts} == {"sih", "dashr"}
    assert all(c.source.tag == "docs" and c.source.url for c in page.contacts)
    assert "fee-for-service" in page.text and "billing codes" in page.text
    # every bullet says where it comes from
    bullets = [ln for ln in page.text.splitlines() if ln.startswith("- ")]
    assert bullets and all("*(" in b or "hpcnav " in b for b in _items(page.text))


def _items(text: str) -> list[str]:
    """Bullets with their continuation lines joined."""
    items: list[str] = []
    for line in text.splitlines():
        if line.startswith("- "):
            items.append(line)
        elif items and line.startswith("  ") and not line.lstrip()[:2].rstrip(".").isdigit():
            items[-1] += " " + line.strip()
    return items


def test_the_template_access_page_loads() -> None:
    pack = load_pack(REPO / "sites" / "_template" / "pack")
    assert pack.access is not None and pack.access.rounds == [] and "SITE NAME" in pack.access.text


def test_only_confirmed_rounds_count(tmp_path: Path) -> None:
    today = date(2026, 10, 23)
    docs = Source(tag="docs", url="https://example.org/rounds")
    guess = Source(tag="inferred")
    page = Access(
        rounds=[
            Round(id="soon", name="Round 1", closes=today + timedelta(days=20), source=docs),
            Round(id="later", name="Round 2", closes=today + timedelta(days=60), source=docs),
            Round(id="gone", name="Round 0", closes=today - timedelta(days=1), source=docs),
            Round(id="guess", name="Round 1b", closes=today + timedelta(days=5), source=guess),
        ]
    )
    assert [r.id for r in page.rounds_closing(today, 28)] == ["soon"]


def test_a_round_closing_raises_an_alert(fake_site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    soon = datetime.now(UTC).date() + timedelta(days=10)
    page = Access(
        rounds=[
            Round(
                id="r1",
                name="2027 round 1",
                closes=soon,
                source=Source(tag="docs", url="https://example.org"),
            )
        ]
    )
    import hpcnav.site as site_module

    real = site_module.site_pack
    monkeypatch.setattr(
        site_module, "site_pack", lambda n: real(n).model_copy(update={"access": page})
    )
    with Store() as store:
        [cfg] = resolve_sites("demo")
        opened, _ = alerts.update(SiteView(cfg, store, open_adapter))
    [r] = [x for x in opened if x["rule"] == "allocation_round"]
    assert r["title"] == f"2027 round 1 at Demo cluster closes on {soon:%d %b %Y}"
    assert r["link"] == "/status"


def test_access_command(fake_site: Path) -> None:
    code, out = run("site", "add", "apollo")
    assert code == 0
    code, out = run("access", "--site", "apollo", "--json")
    assert code == 0
    [page] = out["data"]
    assert page["site"] == "apollo" and "DashR" in page["text"]
    assert page["contacts"][0]["name"] == "Sydney Informatics Hub (SIH)"
    code, text = run("access", "--site", "apollo")
    assert "Contacts:" in text and "fee-for-service" in text
    code, out = run("access", "--site", "demo", "--json")
    assert code == 1 and "no access page" in out["warnings"][0]


def test_usage_history_for_an_application(fake_site: Path) -> None:
    in_job_events()
    with Store() as store:
        [cfg] = resolve_sites("demo")
        history = SiteView(cfg, store, open_adapter).usage_history()
    [month] = history["months"]
    assert month["jobs"] >= 8 and month["finished"] == 1 and month["failed"] >= 2
    assert month["gpu_busy_pct"] == 96.0 and month["gpu_samples"] == 15
    assert month["gpu_hours"] > 0
    [record] = history["records"]
    assert record["job"] == "esm2-finetune" and record["git_commit"] == "0123456789abcdef"
    text = usage_summary(history["months"], history["records"])
    assert "GPU-hours as allocated" in text and "96 % busy on average (15 samples)" in text
    assert "1 jobs have a run record" in text

    code, csv_text = run("report", "usage", "--for-application", "--csv")
    assert code == 0
    header, row = csv_text.strip().splitlines()
    assert header.startswith("site,month,jobs,finished,failed,gpu_hours")
    assert row.startswith("demo,") and ",96.0,15" in row
    code, out = run("report", "usage", "--json")
    assert code == 0 and out["data"][0]["summary"].startswith("From ")


def test_usage_history_csv_and_access_page_in_the_api(
    fake_site: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hpcnav.server.app as app_module

    apollo = site_pack("apollo")
    monkeypatch.setattr(app_module, "site_pack", lambda name: apollo)
    with TestClient(create_app(static_dir=tmp_path / "x"), base_url="http://127.0.0.1") as c:
        r = c.get("/api/report/usage.csv")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        assert 'filename="usage-history.csv"' in r.headers["content-disposition"]
        assert r.text.splitlines()[0].startswith("site,month,jobs")
        [site] = c.get("/api/status").json()["sites"]
        access: dict[str, Any] = site["access"]
        assert access["rounds"] == [] and access["contacts"][1]["name"].startswith("Researcher")
        assert access["text"].startswith("# Access and allocations: Apollo")

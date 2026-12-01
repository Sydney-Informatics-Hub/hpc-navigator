"""The dashboard's "Start from a template": the templates listed with their notes and fields, a
filled-in one checked as ``hpcnav submit`` checks it (nothing sent), and submitted with the
same rules: over the approval limits it waits for the researcher's approval."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hpcnav import domains
from hpcnav.server import create_app
from hpcnav.store import Store
from hpcnav.yamlio import load_yaml

from tests.test_actions import sbatch_calls, site
from tests.test_read_commands import fake_site

__all__ = ["fake_site", "site"]  # fixtures, used by name below

TOKEN = "test-token"


@pytest.fixture
def client(site: Path, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(csrf_token=TOKEN, static_dir=tmp_path / "no-pages")
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c


def post(c: TestClient, url: str, body: dict[str, Any]) -> Any:
    return c.post(url, headers={"x-hpcnav-csrf": TOKEN}, json=body)


def test_templates_are_listed_with_notes_and_fields(client: TestClient) -> None:
    out = client.get("/api/templates", params={"site": "demo"}).json()
    assert out["site"] == "demo" and out["can_submit"] is True
    rows = {t["name"]: t for t in out["templates"]}
    assert set(rows) == {"cpu-check", "pytorch-hf"}  # no domain turned on
    cpu = rows["cpu-check"]
    assert cpu["origin"] == "released" and cpu["fields"]["gpu"] == 0
    assert cpu["fields"]["command"].startswith("pwd; nproc")
    assert cpu["notes"] == [
        "Where CPU-only jobs are free (Apollo's are), this costs nothing against your allocation."
    ]
    assert cpu["text"].startswith("# A short CPU-only job")
    domains.turn_on("bioinformatics")
    rows = {t["name"]: t for t in client.get("/api/templates?site=demo").json()["templates"]}
    nf = rows["bioinformatics/nextflow-local"]
    assert nf["origin"] == "domain" and nf["domain"] == "bioinformatics"
    assert not any("THIS-FILE" in n for n in nf["notes"])


def test_a_preview_checks_and_costs_it_and_sends_nothing(client: TestClient, site: Path) -> None:
    body = {"template": "pytorch-hf", "name": "finetune", "gpu": 2, "expected_hours": 3}
    p = post(client, "/api/templates/preview?site=demo", body)
    assert p.status_code == 200, p.json()
    out = p.json()
    assert out["gpus"] == 2 and out["gpu_hours"] == 6 and out["gpu_hours_at_most"] > 6
    assert out["needs_approval"] and "2 GPUs" in out["needs_approval"][0]
    spec = load_yaml(out["text"])
    assert spec["name"] == "finetune" and spec["gpu"] == 2
    assert out["text"].startswith("# PyTorch with Hugging Face")
    # the page sends every field back, the image as shown included: unchanged, it stays put
    shown = client.get("/api/templates?site=demo").json()["templates"][0]["fields"]
    same = post(client, "/api/templates/preview?site=demo", {"template": "cpu-check", **shown})
    assert same.status_code == 200, same.json()
    small = post(client, "/api/templates/preview?site=demo", {"template": "cpu-check"}).json()
    assert small["needs_approval"] == [] and small["summary"].startswith("Submit cpu-check")
    assert sbatch_calls(site) == []  # nothing sent
    with Store() as store:
        assert not store.events(kind="agent.action")  # nothing recorded


def test_a_bad_field_says_why(client: TestClient) -> None:
    r = post(
        client, "/api/templates/preview?site=demo", {"template": "cpu-check", "memory": "lots"}
    )
    assert r.status_code == 409 and "memory" in r.json()["error"]
    r = post(client, "/api/templates/preview?site=demo", {"template": "nope"})
    assert r.status_code == 409 and "there is no template 'nope'" in r.json()["error"]


def test_submit_small_runs_and_large_waits_for_approval(client: TestClient, site: Path) -> None:
    body = {"template": "cpu-check", "command": "echo hello", "reason": "try the page"}
    no_token = client.post("/api/templates/submit?site=demo", json=body)
    assert no_token.status_code == 403
    done = post(client, "/api/templates/submit?site=demo", body).json()
    assert done["status"] == "done" and done["job"].startswith("cpu-check-")
    assert len(sbatch_calls(site)) == 1
    big = {"template": "pytorch-hf", "gpu": 2, "expected_hours": 3, "reason": "the full run"}
    waiting = post(client, "/api/templates/submit?site=demo", big).json()
    assert waiting["status"] == "waiting" and waiting["request_id"]
    assert len(sbatch_calls(site)) == 1  # not sent before approval
    with Store() as store:
        rec = next(
            e for e in store.events(kind="agent.action") if e.payload["command"] == "hpcnav submit"
        )
        assert rec.source == "ui" and rec.payload["reason"] == "try the page"
        assert rec.payload["args"] == ["template=cpu-check"]
    assert (
        post(client, "/api/templates/submit?site=demo", {**body, "reason": ""}).status_code == 422
    )

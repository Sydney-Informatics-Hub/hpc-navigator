"""A demo cluster for working on the dashboard's pages without a real one.

    uv run python tools/demo_site.py serve [--port 8765] [--web web/dist]
    uv run python tools/demo_site.py record web/src/fixtures

``serve`` makes a throwaway HPC Navigator home (never ``~/.hpcnav``) holding a ``demo`` site over
the fake, Slurm-shaped cluster (one job per state, moved to the present) and what jobs would have
written from inside (progress, checkpoints, GPU samples, a guard, a run record), plus a health
check, a few agent calls, a job an agent submitted and a request waiting for approval; then
runs the dashboard on it (Approve shows this machine's real system dialog). The Playwright
tests use it.

``record`` writes the API's answers for that site as JSON, for the web unit tests. Run it again
after changing the API (`npm run gen:api` does not).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
H = 3600
STORAGE = Path(tempfile.mkdtemp(prefix="hpcnav-demo-storage-"))
"""The demo cluster's shared storage and its research data store, as folders on this machine;
recorded fixtures show them as /demo (they must hold no path of this machine)."""
SHOWN_AS = "/demo"


def make(home: Path) -> None:
    """Fill ``home`` (already set as HPCNAV_HOME) with the demo site and its events."""
    from hpcnav.adapters.fake import slurm_stub
    from hpcnav.adapters.fake.contract import NOW, SEED
    from hpcnav.site import user_sites_dir
    from hpcnav.yamlio import dump_yaml

    state = home / "demo-cluster"
    bin_dir = slurm_stub.install_shims(home / "demo-bin", state)
    shift = int(time.time()) - NOW
    jobs = [
        {
            k: (int(v) + shift if k in ("submit", "start", "end") and v is not None else v)  # type: ignore[call-overload]
            for k, v in j.items()
        }
        for j in SEED
    ]
    slurm_stub.seed(state, jobs, now=None, user="jdoe@example.org", gpu_limits={"demo-lab": 4})
    with (state / "logs" / "1004.out").open("a") as fh:
        fh.write(
            "Loading reads from cohortB/\n"
            "Traceback (most recent call last):\n"
            '  File "call_variants.py", line 3, in <module>\n'
            "ModuleNotFoundError: No module named 'pysam'\n"
        )
    data = {
        "schema": "hpcnav.site/1",
        "site": "demo",
        "display_name": "Demo cluster",
        "scheduler": {
            "type": "fake",
            "version": "23.11",
            "connection": "local_cli",
            "cli_paths": [str(bin_dir)],
        },
        "gpu_types": [{"name": "H200", "memory_gb": 141}],
        "storage": {
            "mount_env": "MOUNT",
            "workdir_env": "WORKDIR",
            "mount": str(STORAGE / "scratch"),
            "workdir": str(STORAGE / "scratch" / "jdoe"),
            "events_dir": "$WORKDIR/.hpcnav/events",
        },
        "transfer_routes": ["globus", "sftp", "in_pod_download"],
        "transfer": {
            "remotes": {
                "rds": {
                    "host": "rds.example.org",
                    "roots": [str(STORAGE / "rds")],
                    "user": "jdoe",
                    "about": "the research data store",
                }
            },
            "workspace": "data-transfer-workspace",
        },
        "allocation": {"gpu_hours": 150, "period_start": time.strftime("%Y-%m-01")},
        "maintenance": {
            "notices": [
                {
                    "type": "maintenance",
                    "starts": "2099-10-21T08:00:00Z",
                    "ends": "2099-10-21T17:00:00Z",
                    "text": "Driver update; running jobs are stopped",
                }
            ]
        },
    }
    user_sites_dir().mkdir(parents=True, exist_ok=True)
    (user_sites_dir() / "demo.yaml").write_text(dump_yaml(data))
    _events()
    _doctor()
    _verdicts()
    _alerts()


def _events() -> None:
    from hpcnav.events import new
    from hpcnav.store import Store

    t0 = datetime.now(UTC)
    esm2 = {"type": "workload", "name": "esm2-finetune", "pod": "esm2-finetune-0"}
    crashy = {"type": "workload", "name": "crashy", "pod": "crashy-0"}

    def ev(kind: str, subject: dict[str, Any], minutes: float, **payload: Any) -> Any:
        source = "hpcnav-run" if kind in ("job.record", "job.guard") else "hpcnav-job"
        return new(
            kind,
            site="demo",
            source=source,
            subject=subject,
            time=t0 - timedelta(minutes=minutes),
            payload=payload,
        )

    events = [
        ev("job.record", esm2, 120, command=["python", "train.py", "--epochs", "10"],
           git_commit="0123456789abcdef", git_dirty=False, packages_sha256="ab" * 32,
           image_digest="nvcr.io/nvidia/pytorch@sha256:" + "c" * 64),
        ev("progress", esm2, 3, done=3, total=10, unit="epochs"),
        ev("checkpoint.saved", esm2, 82, path="ckpt/epoch_001.ckpt", verified=True, step=1),
        ev("checkpoint.saved", esm2, 52, path="ckpt/epoch_002.ckpt", verified=True, step=2),
        ev("checkpoint.saved", esm2, 22, path="ckpt/epoch_003.ckpt", verified=True, step=3),
        ev("job.restart", crashy, 4, count=2, exit_code=1),
        ev("job.guard", crashy, 1, guard="crash_loop", limit=2, observed=2, action="stopped"),
    ]  # fmt: skip
    # GPU samples every minute for the last 50: busy about a third of the time, memory low
    for m in range(50, -1, -1):
        util = 34.0 + (7 if m % 3 == 0 else -5 if m % 3 == 1 else 0)
        events.append(
            ev("job.metrics", esm2, m, gpu_util_pct=util, gpu_mem_used_bytes=17 * 2**30,
               gpu_mem_total_bytes=141 * 2**30, power_w=210.0, cpu_cores_used=1.0,
               gpu_count=1, origin="nvml")
        )  # fmt: skip
    for minutes, command, result in (
        (95, "hpcnav doctor", "ok"),
        (60, "hpcnav jobs", "ok"),
        (25, "hpcnav status esm2-finetune", "ok"),
        (10, "hpcnav logs test-run", "ok"),
    ):
        events.append(
            new(
                "agent.action",
                site="demo",
                source="hpcnav",
                subject={"type": "agent", "name": "claude"},
                time=t0 - timedelta(minutes=minutes),
                payload={"command": command, "agent": "claude", "result": result},
            )
        )
    with Store() as s:
        s.add_many(events)
    _acting()


def _acting() -> None:
    """What an agent did through the commands that act (WP2.1): a CPU job it submitted, a
    request waiting for approval, and one the researcher declined."""
    from hpcnav import actions
    from hpcnav.agents import AgentInfo
    from hpcnav.cluster import open_adapter
    from hpcnav.jobspec import parse_spec
    from hpcnav.site import resolve_sites
    from hpcnav.store import Store

    def spec(name: str, gpu: float, hours: float, command: str) -> Any:
        return parse_spec(
            {
                "schema": "hpcnav.jobspec/1",
                "name": name,
                "command": ["bash", "-c", command],
                "gpu": gpu,
                "cpu": 4,
                "memory": "32G",
                "expected_hours": hours,
            }
        )

    [cfg] = resolve_sites("demo", acting=True)
    with Store() as s:
        claude = actions.Context(cfg, s, open_adapter, AgentInfo("claude", "demo-session"))
        actions.submit(
            claude,
            spec("esm2-eval", 0, 1, "python evaluate.py --split test"),
            "check the latest checkpoint on the test split before the full run",
        )
        declined = actions.submit(
            claude,
            spec("esm2-sweep", 1, 12, "python sweep.py --lr 1e-5,3e-5,1e-4"),
            "a learning-rate sweep",
        )
        assert declined.request_id is not None
        actions.decline(actions.Context(cfg, s, open_adapter, AgentInfo(None)), declined.request_id)
        actions.submit(
            claude,
            spec("esm2-full", 2, 6, "python train.py --cohorts all --resume auto"),
            "the full fine-tune on all 12 cohorts, as you asked",
        )
    _transfers(cfg)


def _transfers(cfg: Any) -> None:
    """Data moved through HPC Navigator: a copy from the research data store, checked; one
    approved and waiting for the researcher to type the sftp commands; and the room left."""
    from hpcnav import actions
    from hpcnav.actions import move
    from hpcnav.agents import AgentInfo
    from hpcnav.cluster import open_adapter
    from hpcnav.mover.manifest import build
    from hpcnav.store import Store

    def fill(root: Path, n: int) -> Path:
        for i in range(n):
            (root / f"sample_{i:02d}").mkdir(parents=True, exist_ok=True)
            (root / f"sample_{i:02d}" / "reads.fastq.gz").write_bytes(b"@r\nACGT\n+\n!!!!\n" * 500)
        return root

    def yes(text: str) -> Any:
        return "system-dialog"

    cohort = fill(STORAGE / "rds" / "PRJ-demo" / "cohortA", 6)
    fill(STORAGE / "rds" / "PRJ-demo" / "cohortB", 4)
    manifest = STORAGE / "cohortA.manifest"
    manifest.write_text(build(cohort).to_text())
    with Store() as s:
        claude = actions.Context(cfg, s, open_adapter, AgentInfo("claude", "demo-session"))
        person = actions.Context(cfg, s, open_adapter, AgentInfo(None))
        a = move.plan(claude, f"rds:{cohort}", "cluster:data/cohortA", manifest_file=str(manifest))
        out = move.start(claude, a["id"], "the cohort the fine-tune reads")
        actions.approve(person, out.request_id or 0, gpus=0, gpu_hours=0, confirm=yes)
        fill(STORAGE / "scratch" / "jdoe" / "data" / "cohortA", 6)  # the researcher ran sftp
        move.check(claude, a["id"])
        second = STORAGE / "rds" / "PRJ-demo" / "cohortB"
        b = move.plan(claude, f"rds:{second}", "cluster:data/cohortB")
        out = move.start(claude, b["id"], "the second cohort, for validation")
        actions.approve(person, out.request_id or 0, gpus=0, gpu_hours=0, confirm=yes)
        move.space(person, refresh=True)


def _alerts() -> None:
    """What the collector's loop raises on its first round."""
    from hpcnav import alerts
    from hpcnav.cluster import open_adapter
    from hpcnav.queries import SiteView
    from hpcnav.site import resolve_sites
    from hpcnav.store import Store

    with Store() as s:
        for cfg in resolve_sites(None):
            alerts.update(SiteView(cfg, s, open_adapter))


def _doctor() -> None:
    from hpcnav.cluster import open_adapter
    from hpcnav.doctor import result_events, run_configured
    from hpcnav.site import configured_sites
    from hpcnav.store import Store

    report = run_configured(configured_sites(), open_adapter=open_adapter)
    with Store() as s:
        for site in report.sites:
            s.add_many(result_events(site))


def _verdicts() -> None:
    """What the collector's loop does each round while ``hpcnav serve`` runs."""
    from hpcnav.cluster import open_adapter
    from hpcnav.queries import SiteView
    from hpcnav.site import resolve_sites
    from hpcnav.store import Store

    with Store() as s:
        for cfg in resolve_sites(None):
            SiteView(cfg, s, open_adapter).update_verdicts()


def serve(port: int, web: Path | None) -> None:
    import uvicorn
    from hpcnav.server import create_app

    app = create_app(static_dir=web, collect=True)
    print(f"Demo dashboard at http://127.0.0.1:{port}/  (home {os.environ['HPCNAV_HOME']})")
    sys.stdout.flush()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", server_header=False)


def record(out: Path) -> None:
    from fastapi.testclient import TestClient
    from hpcnav.server import create_app

    app = create_app(csrf_token="demo-token", static_dir=Path(os.devnull), stream_max_s=0.1)
    out.mkdir(parents=True, exist_ok=True)
    calls = {
        "session": "/api/session",
        "home": "/api/home",
        "jobs": "/api/jobs?all=true",
        "job-esm2": "/api/jobs/demo/1001",
        "job-test-run": "/api/jobs/demo/1004",
        "job-waiting": "/api/jobs/demo/1002",
        "logs-test-run": "/api/jobs/demo/1004/logs",
        "status": "/api/status",
        "settings": "/api/settings",
        "doctor": "/api/doctor",
        "activity": "/api/activity",
        "approvals": "/api/approvals?all=true",
        "alerts": "/api/alerts",
        "data": "/api/data",
    }
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        recorded_at = datetime.now(UTC).isoformat()
        for name, url in calls.items():
            r = c.get(url)
            r.raise_for_status()
            text = json.dumps(r.json(), indent=2, sort_keys=True) + "\n"
            (out / f"{name}.json").write_text(text.replace(str(STORAGE), SHOWN_AS))
    meta = {"recorded_at": recorded_at, "by": "tools/demo_site.py record"}
    (out / "recorded.json").write_text(json.dumps(meta, indent=2) + "\n")
    home = os.environ["HPCNAV_HOME"]
    private = (home, str(STORAGE), tempfile.gettempdir())
    leaks = [p.name for p in out.glob("*.json") if any(x in p.read_text() for x in private)]
    if leaks:
        sys.exit(f"recorded files hold this machine's paths: {leaks}")
    print(f"Recorded {len(calls)} answers in {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the dashboard on the demo site")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--web", type=Path, help="built pages (default: the package's)")
    r = sub.add_parser("record", help="write the API's answers as JSON")
    r.add_argument("out", type=Path)
    args = parser.parse_args()

    home = Path(tempfile.mkdtemp(prefix="hpcnav-demo-"))
    os.environ["HPCNAV_HOME"] = str(home)
    os.environ.setdefault("HPCNAV_AGENT", "demo")
    make(home)
    if args.cmd == "serve":
        serve(args.port, args.web.resolve() if args.web else None)
    else:
        record(args.out)


if __name__ == "__main__":
    main()

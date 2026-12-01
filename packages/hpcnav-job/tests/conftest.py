import os
from typing import Dict, Iterator

import pytest


@pytest.fixture
def job_env(tmp_path, monkeypatch) -> Iterator[Dict[str, str]]:  # type: ignore[no-untyped-def]
    """A job identity and an events folder, with no scheduler variables leaking in."""
    for var in list(os.environ):
        if var.startswith(("HPCNAV_", "SLURM_", "PBS_")):
            monkeypatch.delenv(var)
    env = {
        "HPCNAV_EVENTS_DIR": str(tmp_path / "events"),
        "HPCNAV_SITE": "testsite",
        "HPCNAV_PROJECT": "lab",
        "HPCNAV_USER": "jdoe",
        "HOSTNAME": "esm2-finetune-0-1",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    yield env

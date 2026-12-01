from __future__ import annotations

from pathlib import Path

import pytest
from hpcnav.adapters.fake.contract import site_config
from hpcnav.cluster import open_adapter
from hpcnav.jobspec import (
    SpecRefused,
    check_spec,
    estimate_gpu_hours,
    load_spec,
    memory_bytes,
    parse_spec,
)

SPEC = """schema: hpcnav.jobspec/1
name: esm2-finetune
command: [python, train.py, --epochs, "10"]
gpu: 1
cpu: 8
memory: 64G
expected_hours: 6
env: {HF_HOME: /data/hf}
extensions:
  fake: {partition: gpu}
  othersched: {image: nvcr.io/nvidia/pytorch:25.01-py3}
"""


def test_a_spec_loads(tmp_path: Path) -> None:
    f = tmp_path / "job.yaml"
    f.write_text(SPEC)
    spec = load_spec(f)
    assert spec.name == "esm2-finetune" and spec.command[-1] == "10"
    assert spec.to_dict()["schema"] == "hpcnav.jobspec/1"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"gpus": 8}, "gpus"),  # a typo must not be ignored
        ({"name": "Has Spaces"}, "name"),
        ({"command": []}, "command"),
        ({"expected_hours": 0}, "expected_hours"),
        ({"memory": "lots"}, "memory"),
        ({"env": {"1BAD": "x"}}, "env"),
        ({"schema": "hpcnav.jobspec/2"}, "schema"),
    ],
)
def test_bad_specs_are_refused(change: dict[str, object], message: str) -> None:
    data = {
        "schema": "hpcnav.jobspec/1",
        "name": "ok",
        "command": ["true"],
        "expected_hours": 1,
    } | change
    with pytest.raises(SpecRefused, match=message):
        parse_spec(data)


def test_memory_units() -> None:
    assert memory_bytes("64G") == 64 * 10**9
    assert memory_bytes("64GiB") == 64 * 2**30
    assert memory_bytes("512Mi") == 512 * 2**20
    assert memory_bytes(None) is None


def test_gpu_presets_and_estimate() -> None:
    site = site_config()
    spec = parse_spec(
        {
            "schema": "hpcnav.jobspec/1",
            "name": "p",
            "command": ["true"],
            "gpu": "one-gpu",
            "expected_hours": 3,
        }
    )
    assert estimate_gpu_hours(spec, site) == 3
    with pytest.raises(SpecRefused, match="preset 'two-gpus' is not defined"):
        estimate_gpu_hours(spec.model_copy(update={"gpu": "two-gpus"}), site)


def test_check_spec_validates_its_own_block_and_warns_about_others(tmp_path: Path) -> None:
    f = tmp_path / "job.yaml"
    f.write_text(SPEC)
    spec = load_spec(f)
    adapter = open_adapter(site_config())
    checked = check_spec(spec, site_config(), adapter)
    assert checked.gpu == 1 and checked.gpu_hours == 6
    assert checked.extension == {"signal": "B:TERM@300", "partition": "gpu"}
    assert checked.warnings == [
        "extensions.othersched is ignored at fake-demo (its scheduler is fake)"
    ]
    bad = spec.model_copy(update={"extensions": {"fake": {"partiton": "gpu"}}})
    with pytest.raises(SpecRefused, match="partiton"):
        check_spec(bad, site_config(), adapter)

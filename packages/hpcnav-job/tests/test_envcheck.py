import json

from hpcnav_job import envcheck
from hpcnav_job.envcheck import driver_cuda, run_checks


def status(results: "list[dict[str, str | None]]", check: str) -> "str | None":
    return next(r for r in results if r["check"] == check)["status"]


def test_driver_branches() -> None:
    assert driver_cuda("580.82.07") == (13, 0)
    assert driver_cuda("550.127.05") == (12, 4)
    assert driver_cuda("460.1") is None
    assert driver_cuda("bogus") is None


FOLDERS = {
    "/usr/local/cuda/compat/lib.real": ["libcuda.so", "libcuda.so.1", "libcuda.so.575.57.08"],
    "/usr/local/nvidia/lib64": ["libcuda.so.1", "libcuda.so.580.82.07"],
    "/opt/venv/compat": ["libcuda.so.550.54.15"],
}


def fake_listdir(folder: str) -> "list[str]":
    if folder not in FOLDERS:
        raise FileNotFoundError(folder)
    return FOLDERS[folder]


def test_a_listed_but_absent_compat_folder_is_harmless() -> None:
    """NGC 25.06 lists /usr/local/cuda/compat/lib, which exists only in forward-compat mode."""
    env = {"LD_LIBRARY_PATH": "/usr/local/cuda/compat/lib:/usr/local/nvidia/lib64"}
    assert status(run_checks(env, "580.82.07", {}, fake_listdir), "compat-library") == "pass"


def test_an_older_libcuda_on_the_path_fails() -> None:
    env = {"LD_LIBRARY_PATH": "/opt/venv/compat:/usr/local/nvidia/lib64"}
    r = run_checks(env, "580.82.07", {}, fake_listdir)
    assert status(r, "compat-library") == "fail"
    assert "error 803" in str(r[0]["message"]) and "550.54.15" in str(r[0]["message"])


def test_a_newer_libcuda_is_forward_compatibility() -> None:
    env = {"LD_LIBRARY_PATH": "/usr/local/cuda/compat/lib.real"}
    assert status(run_checks(env, "550.127.05", {}, fake_listdir), "compat-library") == "warn"


def test_cuda_builds_against_the_driver() -> None:
    assert (
        status(run_checks({}, "580.82.07", {"torch": "2.7.0 (CUDA 12.8)"}), "cuda-vs-driver")
        == "pass"
    )
    newer_major = run_checks({}, "550.127.05", {"torch": "2.9.0 (CUDA 13.0)"})
    assert status(newer_major, "cuda-vs-driver") == "fail"
    newer_minor = run_checks({}, "550.127.05", {"nvidia-cuda-runtime-cu12": "12.8.90"})
    assert status(newer_minor, "cuda-vs-driver") == "warn"
    assert status(run_checks({}, None, {"torch": "2.7.0 (CUDA 12.8)"}), "cuda-vs-driver") == "warn"


def test_main_writes_one_event(job_env, capsys) -> None:  # type: ignore[no-untyped-def]
    code = envcheck.main(["--name", "esm", "--driver", "580.82.07"])
    out = json.loads(capsys.readouterr().out)
    assert out["name"] == "esm" and code in (0, 1, 2)
    events_dir = job_env["HPCNAV_EVENTS_DIR"]
    import glob

    [path] = glob.glob(events_dir + "/*/*.jsonl")
    with open(path) as fh:
        [event] = [json.loads(line) for line in fh]
    assert event["kind"] == "check.result" and event["subject"] == {
        "type": "check",
        "name": "env:esm",
    }

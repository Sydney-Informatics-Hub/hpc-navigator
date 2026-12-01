from __future__ import annotations

from hpcnav.agents import detect
from hpcnav.redact import redact


def test_agent_detection_order() -> None:
    assert detect({}).app is None  # a person typed it
    assert detect({"CLAUDECODE": "1"}).app is None  # also set in IDE terminals people type in
    child = detect(
        {"CLAUDE_CODE_CHILD_SESSION": "1", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s1"}
    )
    assert (child.app, child.session) == ("claude-code", "s1")
    desktop = detect({"CLAUDE_CODE_ENTRYPOINT": "claude-desktop", "CLAUDE_CODE_CHILD_SESSION": "1"})
    assert desktop.app == "claude-desktop"
    assert detect({"AI_AGENT": "claude-code_2-1-299_agent"}).app == "claude-code"
    assert detect({"HPCNAV_AGENT": "codex", "CLAUDE_CODE_CHILD_SESSION": "1"}).app == "codex"
    assert detect({"CLAUDE_CODE_CHILD_SESSION": "1"}, flag="my-agent").app == "my-agent"


def test_redact_secrets_and_identities() -> None:
    text = (
        "user jdoe@uni.example.edu on gpu-node-07.cluster.example.org (10.1.2.3) "
        "token=abc123 Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig "
        "sha " + "a" * 40
    )
    out = redact(text, names=["node-b"])
    for gone in ("jdoe@", "gpu-node-07", "10.1.2.3", "abc123", "eyJhbGci", "a" * 40):
        assert gone not in out
    assert "<user>" in out and "<host>" in out and "<ip>" in out


def test_restricted_mode_hides_files() -> None:
    text = "reading /data/patient_0042/sample.fastq.gz and ckpt.pt"
    assert "patient_0042" in redact(text)
    hidden = redact(text, restricted=True)
    assert "patient_0042" not in hidden and "sample.fastq" not in hidden and "ckpt.pt" not in hidden


def test_extra_names() -> None:
    assert (
        redact("Stuck starting on node node-03", names=["node-03"])
        == "Stuck starting on node <name>"
    )

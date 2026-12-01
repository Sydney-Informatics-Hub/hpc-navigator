"""Read-only probes for PBS, a small start: extend it as an adapter for PBS is written."""

from __future__ import annotations

from hpcnav.site.probes import probe

plugin_api = 1
FAMILY = "pbs"
CONNECTION = "ssh"
PROGRAMS = {"qstat", "qsub", "pbsnodes"}
PROBES = (
    probe("version", "which PBS version", "qstat", "--version"),
    probe("queues", "queues and their limits", "qstat", "-Q"),
    probe("nodes", "nodes and their resources", "pbsnodes", "-aS"),
    probe("version-qsub", "which qsub", "qsub", "--version"),
)

"""Read-only probes for Slurm, for a site with no adapter yet. Each command shows the person's
own jobs or the cluster's public setup; none of them changes anything. Some need a recent
Slurm (``--me``, ``--json``): where one fails, that is recorded as the answer."""

from __future__ import annotations

from hpcnav.site.probes import probe

plugin_api = 1
FAMILY = "slurm"
CONNECTION = "ssh"
PROGRAMS = {"sinfo", "scontrol", "squeue", "sacct", "sbatch", "apptainer", "singularity"}
HISTORY = "JobID,JobName%30,Partition,AllocTRES%60,State,ExitCode,Elapsed,Start,End"
PROBES = (
    probe("version", "which Slurm version", "sinfo", "--version"),
    probe(
        "partitions",
        "partitions, time limits, nodes and GPUs (gres)",
        *("sinfo", "-o", "%P %a %l %D %G"),
    ),
    probe("partition-detail", "each partition's settings", "scontrol", "show", "partition"),
    probe(
        "config", "how the cluster is set up, e.g. what it accounts", "scontrol", "show", "config"
    ),
    probe("queue", "your jobs now", "squeue", "--me"),
    probe("queue-json", "your jobs now, if this Slurm can print JSON", "squeue", "--me", "--json"),
    probe(
        "history",
        "your jobs of the last week, with the resources they asked for",
        *("sacct", "-X", "--starttime", "now-7days", "--format", HISTORY),
    ),
    probe(
        "history-json",
        "the same, if this Slurm can print JSON",
        *("sacct", "-X", "--starttime", "now-7days", "--json"),
    ),
    probe("accounting-fields", "what sacct can report", "sacct", "--helpformat"),
    probe("help-sbatch", "the flags a job takes", "sbatch", "--help"),
    probe("help-squeue", "squeue's options", "squeue", "--help"),
    probe(
        "containers-apptainer", "whether Apptainer is on the login node", "apptainer", "--version"
    ),
    probe(
        "containers-singularity",
        "whether Singularity is on the login node",
        *("singularity", "--version"),
    ),
)

"""Read-only probes for Run:ai (the commands the Run:ai dialects already use to read)."""

from __future__ import annotations

from hpcnav.site.probes import probe

plugin_api = 1
FAMILY = "runai"
CONNECTION = "local_cli"
PROGRAMS = {"runai"}
PROBES = (
    probe("version", "which CLI version, so which dialect", "runai", "version"),
    probe("whoami", "who the CLI is signed in as", "runai", "whoami"),
    probe(
        "projects", "the projects and their quotas", "runai", "project", "list", "--json", "--raw"
    ),
    probe("help", "the commands the CLI has", "runai", "--help"),
    probe(
        "help-submit",
        "the flags a job takes",
        *("runai", "training", "standard", "submit", "--help"),
    ),
    probe(
        "trainings",
        "your training jobs",
        *("runai", "training", "list", "-p", "{project}", "--json", "--raw"),
    ),
    probe(
        "workspaces",
        "your workspaces",
        *("runai", "workspace", "list", "-p", "{project}", "--json", "--raw"),
    ),
)

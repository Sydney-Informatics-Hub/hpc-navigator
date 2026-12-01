# HPC Navigator (`hpcnav`)

Let your AI agent run your GPU cluster jobs, with you in charge.

HPC Navigator is a researcher's app between your AI agent and a shared GPU cluster. The agent
(Claude, Codex or any agent that can run a command) still works out what you ask for. HPC
Navigator gives it tested commands and the cluster's know-how, enforces the rules, records every
action, and shows you in plain words what your jobs, your GPUs and your agent are doing, on a
dashboard beside the chat. A request for more than one GPU or eight GPU-hours waits for your
fingerprint, PIN or password in a system dialog the agent cannot answer. There is no AI inside,
and it works without an agent too.

## Install

The easiest way is to ask your agent, in Claude Desktop's Code tab, Claude Code or Codex:

> Install HPC Navigator with `uv tool install hpcnav`, then set it up for me.

It asks you what it needs in the chat, one question at a time; signing in to the cluster stays
your own step. In a terminal instead:

```bash
uv tool install hpcnav        # or: pipx install hpcnav
hpcnav setup                  # one question per run, saying what to run next; --run applies it
hpcnav doctor                 # one result and one fix per check
hpcnav serve --open           # the dashboard, on this machine only
```

`hpcnav` needs Python 3.11 or later. Inside jobs, the guards and checkpoint helpers come from
[`hpcnav-job`](https://pypi.org/project/hpcnav-job/), which needs only Python 3.9 or later.

## Clusters

NVIDIA Run:ai is supported in full, and in use on Apollo at the University of Sydney. Slurm and
PBS Pro have read-only probes for setting up a site, but no adapter yet. Without an adapter, the
guards, progress and efficiency verdicts inside jobs still work.

## More

- Website: https://sydney-informatics-hub.github.io/hpc-navigator/
- Source, issues and how to add your cluster: https://github.com/Sydney-Informatics-Hub/hpc-navigator
- Licence: Apache-2.0. Developed at the Sydney Informatics Hub, a Core Research Facility of the
  University of Sydney.

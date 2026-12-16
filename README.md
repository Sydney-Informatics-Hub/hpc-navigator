# HPC Navigator

**Let your AI agent run your GPU cluster jobs, with you in charge.**

[![arXiv](https://img.shields.io/badge/arXiv-2612.00960-b31b1b)](https://arxiv.org/abs/2612.00960)
[![Website](https://img.shields.io/badge/website-GitHub%20Pages-12627a)](https://sydney-informatics-hub.github.io/hpc-navigator/)
[![PyPI](https://img.shields.io/pypi/v/hpcnav?label=hpcnav)](https://pypi.org/project/hpcnav/)
[![CI](https://github.com/Sydney-Informatics-Hub/hpc-navigator/actions/workflows/ci.yml/badge.svg)](https://github.com/Sydney-Informatics-Hub/hpc-navigator/actions/workflows/ci.yml)
[![Licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue)](LICENSE)

**[Website](https://sydney-informatics-hub.github.io/hpc-navigator/)** ·
**[Paper on arXiv](https://arxiv.org/abs/2612.00960)**

HPC Navigator is a researcher's app between your AI agent and a shared GPU cluster. The agent
(Claude, Codex or any agent that can run a command) still works out what you ask for. HPC
Navigator gives it tested commands and the cluster's know-how, enforces the rules, records every
action, and shows you in plain words what your jobs, your GPUs and your agent are doing. There
is no AI inside, and it works without an agent too.

> **Research prototype.** HPC Navigator is experimental software and not a service of the Sydney
> Informatics Hub or the University of Sydney.

<p align="center">
  <img src="site/assets/img/dashboard-home.png" width="760" alt="The HPC Navigator dashboard: a request to submit a job on 2 GPUs for about 12 GPU-hours waits for approval with its reasons, above problems ranked by the GPU-hours at stake, each with one next step.">
  <br><em>The dashboard your agent opens beside the chat (demo data).</em>
</p>

## What it does

- **Plain words, one next step.** "Restarting after a crash (attempt 3)" instead of `Pending`.
  Every problem comes with one fix, and `hpcnav doctor` checks access, sign-in, versions and
  storage.
- **A record of every action.** Each command your agent runs is logged with the reason it gave,
  and stays readable after the chat closes and the scheduler forgets the job.
- **Guards inside every job.** `hpcnav-run` stops crash loops, caps a run at 1.5 times its
  expected hours, passes SIGTERM on so your code can save a checkpoint, and keeps the log on
  project storage. The guards run on the cluster, so they keep working while your laptop sleeps.
- **GPU efficiency verdicts.** Idle, waiting on the CPU, waiting on data, too big a GPU or
  working well, each with its evidence and one fix. On a shared GPU fraction it judges the job
  by its own processes, or says why it can't.
- **Approvals a model can't give.** A request for more than one GPU or eight GPU-hours waits
  for your fingerprint, PIN or password in a system dialog. So does an agent's eleventh
  submission within an hour. Nothing in HPC Navigator deletes a job or data.
- **Knowledge as data.** Cluster quirks, known errors and how-to pages for the agent live in
  layers (general, per cluster, per field of research, your own), each fact with its source.
  Your agent can add to them with one approval.
- **The paperwork.** GPU-hours by project and month for grant reports, usage history for
  allocation applications, and a draft methods paragraph for each job.

## Get started

You need an account on a supported cluster, a computer with macOS, Windows or Linux, and
[uv](https://docs.astral.sh/uv/), which your agent can install for you.

### With your agent

In Claude Desktop's Code tab, Claude Code or Codex, ask:

> Install HPC Navigator with `uv tool install hpcnav`, then set it up for me.

`hpcnav setup` works out one question at a time (your institution, cluster, access, project and
folder) for the agent to ask you in the chat, and changes nothing until you agree. It then writes
your site settings (`~/.hpcnav/sites/NAME.yaml`), puts the Claude skill or Codex's `AGENTS.md`
and the recommended agent settings where your app reads them, and runs `hpcnav doctor`.
Signing in to the cluster stays your own step; the agent never handles your password.

From then on the agent opens the dashboard in its own browser pane before its first command on
your jobs; your app asks you once to allow `hpcnav serve`. Approving, and stopping everything
the agent started, stay yours. For a chat-only app, paste the output of
`hpcnav jobs --for-chat`, which removes names and tokens.

### In a terminal

```bash
uv tool install hpcnav        # or: pipx install hpcnav
hpcnav setup                  # one question per run, saying what to run next; --run applies it
hpcnav doctor                 # one result and one fix per check
hpcnav serve --open           # the dashboard at http://127.0.0.1:8765/ (this machine only)
```

Reading:

```bash
hpcnav jobs                   # your jobs in plain words; --json for agents, --for-chat to paste
hpcnav what-changed           # catch up since you last asked
hpcnav verdict JOB            # is this job using its GPU well?
hpcnav allocation             # GPU-hours used, the forecast, and your project's GPUs in use
hpcnav sync                   # bring in your jobs' progress, checkpoints and guards (a free CPU job)
```

Acting, always with a reason (each one is recorded):

```bash
hpcnav new-job pytorch-hf --name my-model   # a starter job spec to edit (cpu-check for a free test)
hpcnav submit my-model.yaml --reason "..."  # under hpcnav-run; over 1 GPU or 8 GPU-hours it waits
hpcnav approvals                            # what waits for your approval
hpcnav approve 7 --gpus 2 --gpu-hours 12    # your fingerprint, PIN or password
hpcnav stop JOB --reason "..."              # also: rerun, extend --hours N, suspend
```

### Inside your jobs

`hpcnav submit` wraps your command for you. To use the guards and helpers in your own scripts,
`pip install hpcnav-job` (Python 3.9 or later, no dependencies) in the image or in a virtual
environment on project storage:

```bash
hpcnav-run --expected-hours 6 --idle-minutes 30 -- python train.py
```

Checkpoints that save atomically and resume, progress reports and a Hugging Face callback are in
[`packages/hpcnav-job/README.md`](packages/hpcnav-job/README.md).

### Removing it

`hpcnav site alias <name> --remove` (if you made the short command), `uv tool uninstall hpcnav`,
and delete `~/.hpcnav/` if you want its history gone.

## Supported clusters

| Scheduler | What works |
| --- | --- |
| NVIDIA Run:ai | Everything: reading, submitting, stopping and adapting to new versions. In use on a production cluster (Run:ai 2.26; 2.24 and 2.25 also have dialects). |
| Slurm, PBS Pro | Read-only probes for setting up a site. No adapter yet, so no queue state and no commands that act. |
| Any, or none | The guards, progress and efficiency verdicts inside jobs, and your site's facts, docs and contacts. |

Domain packs add a field of research: starter jobs, tool profiles, known errors in the field's
tools, and readers that turn a tool's trace into progress. The first is bioinformatics
(`hpcnav domain on bioinformatics`), with Nextflow progress per sample and AlphaFold 3 set-up
checks that stop in seconds, before any GPU is used.

## Safety, and its limits

HPC Navigator runs on your computer with your own credentials: no service account, and nothing to
change on the cluster. It keeps metadata, never file contents, and restricted projects hide file
names and sample IDs. A protected core (approvals, limits, the stop rule, no deletes, transfer
folders and checksums, blocked commands, the record) changes only through a reviewed release.

It makes the safe path the easy one; it does not make an agent safe on its own. An agent with a
shell runs as you and could go around HPC Navigator with raw scheduler commands. The recommended
agent settings block the common forms, and the hard limits are the scheduler's quotas and your
agent app's deny rules. Whatever an agent reads is sent to its vendor, so projects with
restricted data need an agent app their institution has approved.

HPC Navigator was built and tested on one production Run:ai cluster between September and
November 2026. Some parts have run live only in part: the guards and verdicts on CPU jobs and
GPU fractions, and the approval dialog on macOS (on Windows and Linux it is tested offline).
How-to pages are tested offline only.

## Add your cluster or your university

Another cluster joins with a site folder (a config and a pack of facts, with no code unless its
scheduler is new); a university lists what it offers on one page. Start with
[`docs/add-your-site.md`](docs/add-your-site.md):

```bash
hpcnav site new mycluster --scheduler slurm   # says what it would create; add --run to write it
hpcnav site add mycluster                     # your own copy of the config, for your account
hpcnav site probe mycluster --scheduler slurm --run   # read-only commands; answers saved, names removed
hpcnav institutions                           # the universities with a page; to add yours: institutions/README.md
```

Contributions that need no code are welcome too: a cluster quirk, a known error and its fix, a
domain pack. See [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Repository layout

| Path | What |
| --- | --- |
| `packages/hpcnav/` | The `hpcnav` command and core library: events, store, sites, connections, adapters, dashboard server |
| `packages/hpcnav-job/` | Runs inside jobs: progress, checkpoints, guards (standard library only, Python >= 3.9) |
| `schema/` | The versioned contracts: events, site config, job spec, and the dashboard API (`api/openapi.json`) |
| `sites/` | One folder per site: `site.yaml`, `pack/` (facts with sources, how-to pages), `hooks.py` |
| `institutions/` | One page per university or institute: its clusters and facilities, who may use them, how to get in |
| `domains/` | One folder per field of research: templates, tool profiles, known errors, glossary, agent knowledge |
| `agent-guide/`, `agent-settings/` | The agent's general guide and how-to pages, and the generated Claude skill, `AGENTS.md` and settings |
| `web/` | The dashboard front end (React, TypeScript, Vite) |
| `site/` | The website, published to GitHub Pages by `.github/workflows/pages.yml` |
| `tools/` | Repository checks, generators (API schema, web client, Figure 1) and the demo cluster (`demo_site.py`) |

[`DESIGN.md`](DESIGN.md) says what we build and why; [`docs/decisions.md`](docs/decisions.md)
records the decisions, with dates.

## Development

Needs [uv](https://docs.astral.sh/uv/) and, for `web/` only, Node 24 or later. The development
Python is pinned to 3.12 (`.python-version`); `hpcnav` supports Python >= 3.11 and `hpcnav-job`
Python >= 3.9.

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run python tools/check_core_neutral.py
uv run hpcnav --version
```

```bash
cd web && npm ci && npm run lint && npm run typecheck && npm test && npm run build
```

To see the dashboard without a cluster, `cd web && npm run build && npm run demo` runs it on a
demo cluster (one job per state, in a throwaway home) at http://127.0.0.1:8765/. For the pages
with live reload, run `npm run demo` (or `hpcnav serve`) and `npm run dev` side by side: Vite
passes `/api` on to port 8765. `npm run test:e2e` runs the browser tests against the demo (after
`npx playwright install chromium`).

After changing the API's models (`packages/hpcnav/src/hpcnav/server/models.py`), regenerate the
committed schema and the web client (`cd web && npm run gen:api`), and record the web tests'
answers again (`uv run python tools/demo_site.py record web/src/fixtures`); tests fail until you
do.

The website is plain HTML in `site/`: preview it with
`python3 -m http.server 8090 --directory site`. Figure 1 is drawn for both the website and the
paper by `uv run python tools/make_fig1.py`; see [`site/README.md`](site/README.md).

Everything runs offline: no cluster, no credentials. See [`CONTRIBUTING.md`](CONTRIBUTING.md).

## Citing

If HPC Navigator helps your research, please cite the paper:

> Haan, S. (2026). HPC Navigator: A Researcher's App for Using Shared GPU Clusters with AI
> Agents. [arXiv:2612.00960](https://arxiv.org/abs/2612.00960).

```bibtex
@misc{haan2026hpcnavigator,
  title         = {{HPC Navigator}: A Researcher's App for Using Shared {GPU} Clusters with {AI} Agents},
  author        = {Haan, Sebastian},
  year          = {2026},
  eprint        = {2612.00960},
  archivePrefix = {arXiv},
  primaryClass  = {cs.DC},
  url           = {https://arxiv.org/abs/2612.00960}
}
```

## Licence

Apache-2.0; see [`LICENSE`](LICENSE). HPC Navigator is developed at the Sydney Informatics Hub, a
Core Research Facility of the University of Sydney, and described in the paper above
([arXiv:2612.00960](https://arxiv.org/abs/2612.00960)). It is a research prototype, not a
service of the Sydney Informatics Hub or the University of Sydney.

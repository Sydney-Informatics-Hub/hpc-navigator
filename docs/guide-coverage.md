# Where the onboarding guide's agent know-how lives in HPC Navigator

The [onboarding guide](https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide)
keeps its own agent skills (`apollo-gpu`, `gpu-efficiency`) for researchers who don't use HPC
Navigator. HPC Navigator carries the same know-how its own way: in code and commands, in
Apollo's site pack (structured entries the code also reads), and in how-to pages the agent reads
when a task needs them (`agent-guide/howto/`, `sites/apollo/pack/howto/`). Each numbered section
of the guide is listed here; a row covers its subsections.

When the guide changes, run `python tools/guide_coverage.py ../gpu-cluster-onboarding-guide`:
it lists sections that are new, gone or changed since the commit below, to port into the place
this table names, and then update the commit.

Checked against: 89b25e5

| Guide section | In HPC Navigator |
| --- | --- |
| APOLLO_AGENT_GUIDE.md §1 | Facts (`no-ssh`, `gpu-types`, workload types), `access.md`; page `resources` |
| APOLLO_AGENT_GUIDE.md §2 | Human steps (VPN, `runai login`, `--attach`, `docker login`, `globus login`); rule 4 of `agent-guide/generic.md`; quirk `whoami-cached-token` |
| APOLLO_AGENT_GUIDE.md §3 | `hpcnav setup` and `setup.yaml`; `hpcnav doctor`; error `runai-not-found` |
| APOLLO_AGENT_GUIDE.md §4 | Code: approvals, limits, the stop rule, blocked commands; rules 1 to 3 of `agent-guide/generic.md` |
| APOLLO_AGENT_GUIDE.md §5 | Page `resources`; facts on fractions and `small-fraction`; `hpcnav submit` (estimate, `--large-shm`, thread limits); `hpcnav allocation` |
| APOLLO_AGENT_GUIDE.md §6 | Recipes below; `hpcnav` commands |
| APOLLO_AGENT_GUIDE.md §6.1 | Human step `runai-login` |
| APOLLO_AGENT_GUIDE.md §6.2 | `hpcnav new-job cpu-check` and `hpcnav submit`; command length check in the adapter |
| APOLLO_AGENT_GUIDE.md §6.3 | `hpcnav doctor` and `hpcnav env`; error `cuda-803`; fact `ngc-compat-folder` |
| APOLLO_AGENT_GUIDE.md §6.4 | Page `workspaces`; quirks on `exec` and suspend |
| APOLLO_AGENT_GUIDE.md §6.5 | `hpcnav submit` with `hpcnav-run` (exit 0, crash-loop guard, time cap, SIGTERM, log on the PVC); start-up watch; quirks and errors on re-created pods |
| APOLLO_AGENT_GUIDE.md §6.6 | Page `python-environments` (general); Apollo specifics in page `resources` |
| APOLLO_AGENT_GUIDE.md §6.7 | `hpcnav move` (plan, start, check) with Globus, sftp and in-pod routes; `hpcnav space` |
| APOLLO_AGENT_GUIDE.md §6.8 | Page `maintenance`; `hpcnav maintenance` |
| APOLLO_AGENT_GUIDE.md §6.9 | Page `long-jobs` (general); `hpcnav-run` |
| APOLLO_AGENT_GUIDE.md §7 | Page `storage`; fact on the 30-day rule; human steps for DashR and a group directory; error `permission-denied-mount-root` |
| APOLLO_AGENT_GUIDE.md §8 | Facts (denied commands, support form, acknowledgement); blocked commands |
| APOLLO_AGENT_GUIDE.md §9 | `errors.yaml` (`hpcnav logs` explains them) |
| APOLLO_AGENT_GUIDE.md §10 | Rule 7 of `agent-guide/generic.md` |
| APOLLO_AGENT_GUIDE.md §11 | Verdicts (`hpcnav verdict`, `hpcnav status`); page `gpu-efficiency` |
| APOLLO_AGENT_GUIDE.md §A | Page `agent-pitfalls` |
| GPU_EFFICIENCY_GUIDE.md §1 | Page `gpu-efficiency` |
| GPU_EFFICIENCY_GUIDE.md §2 | Page `gpu-efficiency`; script `loader_bench.py` |
| GPU_EFFICIENCY_GUIDE.md §3 | `hpcnav submit` states GPUs and GPU-hours before anything runs |
| GPU_EFFICIENCY_GUIDE.md §4 | Verdicts (`verdicts/watch.py`, ported from the guide's `gpu_watch_verdict.py`); shared-GPU rule |
| GPU_EFFICIENCY_GUIDE.md §5 | Page `gpu-efficiency`; scripts `step_profile.py`, `loader_bench.py` |
| GPU_EFFICIENCY_GUIDE.md §6 | Page `gpu-efficiency` |
| GPU_EFFICIENCY_GUIDE.md §7 | Page `gpu-efficiency` (guards); page `long-jobs` (checkpoints, resume test, done-marker) |
| GPU_EFFICIENCY_GUIDE.md §8 | `hpcnav allocation` and `hpcnav report` (the guide's ledger arithmetic, ported) |
| GPU_EFFICIENCY_GUIDE.md §9 | Page `gpu-efficiency` |
| GPU_EFFICIENCY_GUIDE.md §10 | The scheduler adapters and their dialects |
| GPU_EFFICIENCY_GUIDE.md §11 | Rule 7 of `agent-guide/generic.md` |

# Run:ai fixtures, one folder per version

`hpcnav.adapters.runai.replay_stub` answers `runai` commands from these folders; the adapter
contract suite runs against each one (`tests/contract/test_runai_contract.py`). Folder layout is
in the stub's docstring. Names are scrubbed: no real users, projects, nodes, hosts or tokens
(`tests/test_fixture_privacy.py` checks).

## 2.26

**Real** captures (2026-12-16), cut down and scrubbed: two CPU-only jobs, one finished
(`check-done`) and one stopped (`check-stopped`), and a stopped workspace (`demo-ws-real`), in
`describe/` and the lists; `version.txt`. From 2.25: `running-1`, `projects.txt`, `whoami.txt`, and
`project_list.json` without `averageGpuAllocation`, which 2.26 no longer gives.

## 2.25

| File | What it is |
| --- | --- |
| `describe/frac-done.json` | **Real** capture (2026-10-14, Run:ai 2.25): a 0.1-GPU job that crashed twice, then succeeded. From the onboarding guide's `runai_describe_real_fraction.json`; only the workload name `job-a` was changed |
| `describe/crashloop.json` | **Real** capture (2026-10-14, Run:ai 2.25): a CPU-only job re-created 7 times until `BackoffLimitExceeded`. From `runai_describe_real_crashloop.json`; only the name changed |
| `describe/demo-frac-real.json`, `demo-gpu-real.json`, `demo-ws-real.json` | **Real** captures (2026-10-20, Run:ai 2.25) of the user's own ended jobs: 0.1 GPU, 1 GPU and a stopped workspace. Cut down to `general`, `compute`, `podsInfo` and events; names, project, nodes, emails and IPs replaced. They show `podsInfo.pods: null` after the end and events after `Completed` |
| `describe/crash-pending.json` | Synthetic, from a live observation (2026-10-20): a CPU job back in `Pending` between pod re-creations |
| `describe/running-1.json`, `stuck-start.json`, `waiting-1.json`, `crashy.json` | Synthetic, in the real files' shape: running for 2 h on 1 GPU; bound to a node 10 min ago with no `Started`; pending with no pod; running after 2 crashed pods |
| `describe/jupyter-ws.json` | Synthetic workspace, stopped. The shape of `workspace describe` is **not verified** |
| `training_list.json`, `workspace_list.json` | The **real** `list --json --raw` shape (2026-10-20): the three real workloads (cut down, scrubbed), synthetic entries for the other describes, and one workload of another user, to test filtering |
| `version.txt`, `whoami.txt` | In the real format (2026-10-20) |
| `project_list.json` | The **real** `project list --json --raw` shape (2026-10-23), with names, ids and figures replaced. `test-proj` has 2.5 GPUs in use per node pool (constructed: live, the node-pool entry had no `gpu` key while none was in use), and its project-level `quotaStatus` one GPU higher, as the live answer disagreed with its workloads |
| `logs/`, `exec/`, `projects.txt` | Synthetic |

The harness's clock is 2026-10-14T09:00:00Z.

## 2.24

The onboarding guide's four synthetic stand-ins (`runai_describe_whole_gpu.json`, `fraction`,
`recreated_pods`, `running`), unchanged except for their file names, plus a synthetic list. They
were written by hand before any real capture existed, probably with 2.24 in mind; no real 2.24
output was kept.

---
id: maintenance
title: Planned maintenance on Apollo
when: a maintenance window is announced or near, cluster commands fail during one, or work must be checked and resubmitted after one
source: {tag: docs, url: "https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide/blob/89b25e5/ai-agents/APOLLO_AGENT_GUIDE.md", note: "§6.8"}
---
SIH takes Apollo down for updates; the October 2026 window upgraded Run:ai, the GPU driver and the
nodes' operating system. SIH asked users to checkpoint long jobs, plan around the window, move data
they need during it to RDS, and resubmit unfinished jobs afterwards.

`hpcnav maintenance` lists the known notices, the next one first, and `hpcnav alerts` warns when a
window is under 48 hours away while a running job has no checkpoint. Where SIH announces windows is
not confirmed (the October notice reached users directly), so ask the researcher if none is listed.

## Before the window

- **Compare each submission with the window.** Its expected end is `expected_hours`, plus start-up
  (page `workspaces`), plus a margin. Don't start a GPU job or a long transfer that would still be
  running when the window opens, unless it checkpoints and someone will resubmit it; say so when
  asking to submit.
- **Assume maintenance ends jobs rather than pausing them.** Whether Run:ai re-queues, fails or
  deletes them is not known, so plan a resubmit.
- **Record what is in flight.** `hpcnav jobs` lists every job and `hpcnav status JOB` gives one in
  detail (both with `--json`). HPC Navigator keeps what each job ran, for `hpcnav rerun` to use
  afterwards. Note each job's working folder and newest checkpoint step. Logs of deleted pods are lost (quirk
  `logs-lost-on-recreate`), so the job's own log on the PVC is the record.
- **Move anything out of container file systems.** A workspace's `/tmp`, home folder and runtime
  installs go with its pod (quirk `suspend-destroys-pod`).
- **Copy off what the researcher needs during the window**: results, the checkpoint they will
  evaluate, training records. The PVC can only be read from inside a job, and there are none during
  the window. It is also not backed up, and a storage update could lose a checkpoint. Use RDS
  through `hpcnav move` where the project has it (page `storage`), otherwise their own machine. The
  project's data rules still decide what may leave.

## During the window

Cluster commands fail. Don't retry in a loop, and don't read it as a sign-in problem (don't ask for
`runai login`). Tell the researcher the cluster is in maintenance and stop the cluster side of the
work. The exact error seen during a window has not been recorded yet: quote it verbatim when you
see one, so it can be added to the site's known errors.

## After the window

1. **Check the platform again.** Run `hpcnav doctor`, then the reads `runai version`, `runai
   compute list -p PROJECT` and `runai template list -p PROJECT`. Remove `exclude_nodes` from job
   specs: the nodes have changed.
2. **Check storage and environments before any GPU job**, in free CPU jobs through `hpcnav submit`
   (the `cpu-check` template from `hpcnav new-job` is a start): the working tree is intact, and
   the PVC's virtual environment still imports in its image. After a driver change, also run one CUDA operation on a
   fraction; that uses a GPU, so ask first.
3. **Sort every job recorded before the window**, with `hpcnav jobs` (`--all` for older ones) and
   `hpcnav status JOB`, then its folder on the PVC:
   - finished: its done-marker is there; nothing to do;
   - interrupted: no done-marker; note the newest checkpoint step;
   - never started.
4. **Resubmit the interrupted ones** with `hpcnav rerun JOB --reason "..."`, adding `--hours` for
   the time left. This is safe only if the job resumes from its newest checkpoint and a done-marker
   makes a finished run do nothing (general page `long-jobs`); say so if it doesn't. Ask first, in
   one message listing each job, its GPUs and its remaining hours.
5. **Report** which jobs resumed from which step, and the GPU-hours spent recomputing steps since
   the last checkpoint.

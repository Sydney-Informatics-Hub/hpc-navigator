---
id: workspaces
title: Interactive workspaces on Apollo
when: the researcher wants an interactive session, Jupyter, RStudio or a file browser on Apollo, or you need to work inside, suspend or reach a running workspace
source: {tag: docs, url: "https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide/blob/89b25e5/ai-agents/APOLLO_AGENT_GUIDE.md", note: "§6.4"}
---
## Workspace or training

A workspace stays up until it is suspended or deleted; a training runs its command and ends (fact
`workload-types`). Anything unattended goes in a training through `hpcnav submit`: it needs no
terminal, ends on its own, and starts more reliably than a workspace (quirk
`cpu-workspace-pending`). Use a workspace only when a person wants to work interactively.

## Creating one is the researcher's step

You cannot submit a workspace yourself: raw submit commands are blocked for agents. Offer the
researcher one of these and fill in every value for them.

**From the web UI** (<https://gpu.sydney.edu.au/>), for Jupyter, RStudio or a file browser: pick
the site environment and template that match (page `resources`); the CONNECT button opens it.

**An attached shell**, for a quick look around (human step `attach`). Give them this to run in
their own terminal; the trailing delete cleans up when they exit:

```bash
W=shell-$(date +%H%M%S)
runai workspace submit $W -p PROJECT -i IMAGE \
  --cpu-core-request 2 --cpu-memory-request 8G --run-as-user \
  --existing-pvc claimname=PVC,path=MOUNT \
  --pod-running-timeout 10m --attach ; \
runai workspace delete $W -p PROJECT
```

Tell them two things first: the shell opens in the container's home folder, not the project
folder, so `cd` there; and everything outside the PVC mount is lost on exit.

**A reserved workspace** you can then work in without a terminal. Give them this; with a GPU, say
what it will spend while it stays up:

```bash
runai workspace submit devbox -p PROJECT -i IMAGE --compute PRESET --run-as-user \
  --existing-pvc "claimname=PVC,path=MOUNT" --working-dir WORKDIR \
  --command -- bash -c 'trap : TERM INT; sleep infinity & wait'
```

## Working inside a running workspace

These read, and are allowed: `runai workspace list -p PROJECT`, `runai workspace describe NAME -p
PROJECT`, `runai workspace logs NAME -p PROJECT`. `hpcnav jobs` and `hpcnav status NAME` show it in
plain words.

`runai workspace exec NAME -p PROJECT -- CMD` runs one command inside it, with no terminal needed.
Agent settings ask the researcher each time, because it can run anything. Use it to look and
check; put real work in a training through `hpcnav submit`.

- It runs in the workspace's `--working-dir`. Your local variables are not in the pod: pass them
  inline in the command.
- It hides the remote exit code (quirk `exec-hides-exit-code`, error `exec-exit-code`).
- Piped input does not work (error `exec-no-tty`), and a command is capped at 10,000 characters
  (quirk `command-length-cap`). So never paste code through it; put code on the PVC (general page
  `python-environments`).
- Start anything long with `nohup CMD > WORKDIR/logs/NAME.log 2>&1 &` and read the log with short
  calls, so a dropped connection kills nothing.

`runai workspace port-forward NAME -p PROJECT --port LOCAL:REMOTE --address localhost` reaches a
service in the workspace from the researcher's machine. It blocks while the tunnel is open and
prints `port-forward started` when it is up; run it in the background and stop it when done. Keep
`--address localhost`; `0.0.0.0` needs privileges.

## Suspend, resume, delete

A workspace holding a GPU spends the allocation whether or not it computes. Suspend it as soon as
the work pauses, and tell the researcher about any workspace left running:

```bash
hpcnav suspend NAME --reason "idle since the notebook finished"
```

`hpcnav stop NAME` does the same for a workspace. Someone else's workspace waits for approval.

Suspending destroys the pod (quirk `suspend-destroys-pod`): only the PVC survives. Anything that
must outlast a suspend belongs on the PVC or in the image. While it is suspended, `exec` fails with
`pod not found` (error `exec-pod-not-found`); check its state with `hpcnav status NAME` first.

Resuming and deleting are the researcher's steps, from the web UI or their own terminal (`runai
workspace resume NAME -p PROJECT`, `runai workspace delete NAME -p PROJECT`). Delete destroys
everything not on the PVC, so say so before they do.

A CPU-only workspace costs nothing against the GPU allocation, but holds cores and memory on a
shared node; suggest suspending it when idle too. Many researchers assume any idle session is
expensive, so say which it is.

## How long a start takes

Observed 2026-09-29 to 2026-10-01 on Run:ai 2.24; the October 2026 node update may have emptied
image caches.

| Workload | Start-up seen |
| --- | --- |
| Training, image cached on the node | 12 s to about 2.5 min |
| Fractional-GPU training, image cached | 2 min 23 s in `ContainerCreating` |
| CPU workspace | 20 s fresh; about 5 min on resume; over 13 min in `Init:0/1` (twice) |
| CPU workspace with a large `/dev/shm` and an empty `-e` variable | never started in 41 min (seen once, cause unknown) |
| Any pod on one node, three days running | hung with no events; started in about 15 s elsewhere (quirk `stuck-container-creating`) |

Images are cached per node, and a node cannot be chosen, only excluded. So a workspace may take
minutes; don't make anything wait on one starting.

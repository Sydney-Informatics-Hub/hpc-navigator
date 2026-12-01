---
id: storage
title: Storage on Apollo
when: a project has no PVC or no folder to write in, files can't be written or shared, or results need keeping beyond 30 days
source: {tag: docs, url: "https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide/blob/89b25e5/ai-agents/APOLLO_AGENT_GUIDE.md", note: "§7.1, §7.2, §7.3"}
---
Containers are disposable: the only storage that outlives a job is the project's PVC, network
storage mounted into every job. A project gets one in one of two ways.

## Its own PVC, through DashR

Apollo access is granted per DashR project, and the storage comes with it. Enabling it is the Chief
Investigator's or project administrator's step (human step `dashr-provisioning`): give them the
steps and wait.

Once they finish, a provisioner creates a Run:ai project named after the DashR shortcode, signs in
every DashR member through single sign-on, and makes the project a PVC (1 TB by default, per SIH's
onboarding guide). Before they start, tell them:

- **Every DashR member gets in**, to the compute and to the storage. Decide membership first.
- **The shortcode must start with a lower-case letter.** One that doesn't (all digits, say) can
  make provisioning fail.
- **Members from sanctioned countries** must be declared to SIH, and limit what the project can
  use.
- **It takes time.** Until it finishes, the web UI may say "you do not have the required
  permissions". That is expected: wait and try again.

Check that it landed with reads: the project in `runai project list`, its PVC in `runai pvc list -p
PROJECT`, then `hpcnav doctor`. No PVC means the researcher asks support (fact `support`).

## A shared PVC, in someone else's project

A member of an existing project (a lab's or a facility's) uses that project's PVC:

```
MOUNT/            root-owned, readable by the project group, not writable by members
└── FOLDER/       made by an admin, writable by the project group
```

Writing at the mount root fails (fact `mount-root-not-writable`, error
`permission-denied-mount-root`). If the work has no folder yet, an admin must make one; members
cannot, and there is no sudo. That is the researcher's request to support (human step
`group-directory`).

**What you write carries your user id and primary group.** In a folder with default ACLs, new
folders inherit them (a job's `mkdir` came out `drwxrwx---+`, observed 2026-10-14). Folders made by
a copyparty upload came out `750` and files `660` (observed 2026-09-29): others in the group could
read them but not add to them. For a folder other members must write to, start the job's command
with `umask 002`:

```yaml
command: [bash, -c, "umask 002 && python train.py"]
```

To open up files already written, run `chmod -R g+w FOLDER` on your own files in a CPU job through
`hpcnav submit`. The modes Globus writes are not known yet; check with `ls -ln` after the first
transfer.

Tell researchers who expect an ordinary file system:

1. Everything written is readable by the whole project. Settle what data may go there first.
2. It is not backed up. It is working space, never the only copy.
3. It can't be browsed from a laptop: only from inside a job or a file-browser workspace. `hpcnav
   space` shows its free space and the folders by size.

If one group's data must be hidden from another's, the answer is a separate DashR project, which
brings its own Run:ai project and PVC.

## The 30-day rule

The PVC is free, temporary and not backed up, and unused files must be deleted within 30 days of a
job finishing (fact `retention-30-days`). So:

- **Copy anything worth keeping to the Research Data Store the day it is made**: trained models,
  exported results, tables. RDS is backed up; the PVC is not.

  ```bash
  hpcnav move plan SRC DST        # the route, sizes and exact steps; sends nothing
  hpcnav move start TRANSFER_ID   # waits for the researcher's approval
  hpcnav move check TRANSFER_ID   # compares the copy with the source's manifest
  ```

  A project without RDS copies to the researcher's own machine, then on to their durable storage.
- **Don't count on a dataset staged on the PVC** being there next month. Keep the command that
  fetches it, and check a path exists before relying on it.
- **When the work is done, offer to clean up**: list what would go and its size (`hpcnav space`),
  and delete only after the researcher says yes, in a CPU job through `hpcnav submit`. The rule is
  their obligation, not a suggestion.

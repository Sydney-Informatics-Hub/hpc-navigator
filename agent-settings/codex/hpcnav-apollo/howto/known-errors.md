# Known errors and their fixes

Read when: a job, its log or a scheduler command fails with a message you don't recognise (hpcnav logs explains these too).
Source: docs: generated from the site pack; each error has a source.

Each line: the message (a regular expression), its cause, the fix.

- `runai: command not found`: The runai CLI is not on the PATH of a non-interactive shell. Fix: Use its full path ($HOME/.runai/bin/runai), or add the folder to scheduler.cli_paths.
- `token has expired|Authentication failed`: The Run:ai sign-in has expired. Fix: Run `runai login` in your own terminal; this step is yours, not the agent's.
- `DNS lookup failed.*no such host`: The university VPN is down (whoami still answers from its cached token). Fix: Reconnect the VPN; this step is yours.
- `not ready to stream: pod is not ready`: The container is still starting, or has just finished (a race of a few seconds). Fix: Wait until the job's phase is final, then read the logs again.
- `must have at most 10000 characters`: The submitted command is over Run:ai's 10,000-character limit. Fix: Send the code separately (a script on the PVC) and run that.
- `inappropriate ioctl for device`: `exec -i` with piped input and no terminal. Fix: Use plain exec calls, sending input in chunks (pvc_sync_code.sh).
- `the object has been modified`: A harmless warning seen on nearly every submission. Fix: Nothing to do.
- `RunaiJob has reached the specified backoff limit`: The container kept exiting with an error, so Run:ai re-created it until its limit. Fix: Read the job's log on the PVC; run the job under hpcnav-run so a crash exits 0 instead of looping.
- `insufficient shared memory \(shm\)|Unexpected bus error encountered in worker`: DataLoader workers ran out of /dev/shm, which is 64 MB without --large-shm. Fix: Resubmit with --large-shm.
- `one of requested resource was not found`: That pod has gone (re-created, or the job finished), and its output with it. Fix: Read the job's own log on the PVC (hpcnav-run --log keeps one).
- `CUDA error 803|unsupported display driver / cuda driver combination`: A forward-compatibility libcuda is loaded over the newer host driver. Fix: Remove /usr/local/cuda/compat/lib from LD_LIBRARY_PATH.
- `Permission denied`: Often, writing at the shared mount root, which is not writable. Fix: Write under the project's own folder ($WORKDIR).
- `sudo: command not found`: There is no sudo in cluster containers, by design. Fix: Move the step into the image's Dockerfile.
- `command terminated with exit code \d+`: The command run with `runai workspace exec` failed with code N; runai itself exits 1 (quirk exec-hides-exit-code). Fix: Read N from the message, then the command's own output or log.
- `pod not found`: The workspace is suspended, so it has no pod (quirk suspend-destroys-pod). Fix: Check its state with `hpcnav status NAME`; resuming it is the researcher's step.
- `insufficient permissions`: The researcher role can't read cluster-wide inventory (`runai node list`, `runai nodepool list`) or change projects, quotas and environments, by design. Fix: Don't retry; for hardware details or an admin change, the researcher asks support (fact support).
- `FailedScheduling|Unschedulable`: The job is Pending with no pod, held by the project's quota or by scheduling. Fix: Read the events in `hpcnav status JOB` (or `runai training standard describe`); wait, or ask for less.
- `no matching manifest for linux/amd64|exec format error`: The image was built for another architecture, such as arm64 on an Apple Silicon Mac; the cluster is x86-64. Fix: Rebuild with `docker buildx build --platform linux/amd64` and push a new version tag.
- `unknown command "logs" for "runai training"`: The training's sub-noun is missing. Fix: Use `hpcnav logs JOB`, or `runai training standard logs`.
- `unknown flag: --project`: Some runai subcommands don't take the long flag name. Fix: Use -p, and check that subcommand's --help.
- `required flag\(s\) "type" not set`: `runai datasource describe` needs the data source's type. Fix: Add --type pvc.

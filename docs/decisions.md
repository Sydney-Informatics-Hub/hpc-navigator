# Decisions

Newest first within each section; started on 2026-10-20 with the decisions made before the
build.

## Implementation decisions (2026-11-06, agent know-how as how-to pages)

| Topic | Decision |
| --- | --- |
| Why | E1 (2026-11-05) showed no advantage over a good skill, and its HPC Navigator arm lacked most of the onboarding guide's know-how: the plan's split (§5A.6) had stopped at the facts. The guide had even verified, on 2026-10-14, that a fraction's busy figure is the whole GPU's, which HPC Navigator lacked |
| Prose and structure | Know-how the agent reads and judges is prose: how-to pages, read when their `when` line fits. Structure (facts, errors, quirks, steps, checks, allowed and blocked commands) only where code also uses it. The agent reads; `hpcnav` acts |
| One format, four layers | Markdown with front matter `{id, title, when, source}`: general (`agent-guide/howto/`), the site's (`<site>/pack/howto/`), domain packs' (`<domain>/howto/`), the researcher's own. A later layer's page with the same id replaces an earlier one. An inferred page is listed, not bundled. Scripts ship only from the reviewed layers (general, domain) |
| Rewritten, not copied | A verbatim copy of the guide with a translation table was tried and dropped (the user, 2026-11-06): two copies, and recipes that contradicted acting through `hpcnav`. The pages are rewritten `hpcnav`-first, keep the guide's evidence tags and refer to pack entries rather than repeat them |
| The researcher's own pages | Through their agent, as a data addition of kind `howto`: drafted, tested (only existing `hpcnav` commands; no blocked command, no `hpcnav approve`, at most 20 KB), approved once in the system dialog, undone with one command, offered upstream with `hpcnav adapt share`. A guardrail on a draft, not a boundary |
| Reaching the agent | `hpcnav setup` records which apps it installed for; `hpcnav agent-files --install` installs again, and `adapt apply`, `adapt undo` and `domain on/off` do it for you |
| Known errors | Moved from the always-loaded instructions to a page generated from the pack's entries (`known-errors`), so Codex's `AGENTS.md` stays well under the 32 KiB Codex reads |
| The guide | Keeps its own `apollo-gpu` and `gpu-efficiency` skills for researchers without HPC Navigator (the user, 2026-11-06). `docs/guide-coverage.md` maps every numbered section to its home here; `tools/guide_coverage.py` lists what changed since, to port |

## Implementation decisions (2026-10-29, the dashboard beside the agent)

| Topic | Decision |
| --- | --- |
| The idea | The researcher watches what is happening, and what their agent does, in a dashboard on the side; nothing for them to start or open (the user, 2026-10-29, after a live test run with no dashboard) |
| The guide | The agent shows it without being asked, before its first `hpcnav` command on the researcher's jobs or data in a session and again if it was closed: `hpcnav serve` as a background process (already running is fine), then `http://127.0.0.1:8765/` in its app's own browser pane (the system browser otherwise), on the page that fits the work (`/jobs/SITE/JOB` for a job it submits or follows), one line to say so. It follows a job there instead of polling the cluster. It no longer asks first in the chat |
| What stays | `hpcnav serve` stays on "ask" in the recommended Claude settings and Codex rules: while it runs it starts free CPU-only check jobs for the event sync, so the agent's app prompts once, which is the researcher's yes. Allowing it silently is the researcher's decision (only an exact command would be safe: `--host` can widen who reaches the dashboard). Approve and "Stop everything my agent started" stay the researcher's |
| Another home | An agent that uses another `HPCNAV_HOME` starts the dashboard with that one, so the dashboard shows what it does |
| Showing the pane (Claude Desktop) | A pane opened by the Browser tool (`navigate` or `preview_start`) stays hidden, so a session that opened the dashboard that way showed the researcher nothing (found by the Claude test). The guide now has the agent call `show_pane` with `pane: "preview"` after opening the page, loading it first if it is deferred |
| Found by the Codex test | The guide said every command takes `--json` and `--site`; `serve` takes neither and Codex's first try failed on it. It now says most commands do, names `hpcnav serve --no-open`, and asks the agent to say in a few words what it is starting before the app's prompt, which only names the command. Codex's prompt text for `serve` says what it does (the dashboard and its free CPU-only check jobs); Claude's permission rules have no text field. `sync` and `doctor --storage` keep the general text |
| Wording | A job that asked for no GPU is never said to hold one: "Stuck starting on node X" without ", and the GPU is held" (`states.plain` takes the job's GPUs; the held-GPU verdict already required one) |

## Implementation decisions (2026-10-29, AlphaFold3 set-up checks; the Start a job page's submit error)

| Topic | Decision |
| --- | --- |
| Check first, in the command | Each AlphaFold3 template's `bash -c` script tests for what it reads under `$WORKDIR/alphafold3/` before the `cd /app/alphafold` the image needs, so the check runs in the job where the files are, with no new rule in core. Every missing thing gets a line on stderr, then exit 1: the job reads as failed (a non-zero `job.exit`), and `hpcnav-run` doesn't let Run:ai re-create the pod |
| What each one checks | `alphafold3-align`: the input JSON (`$JOB_NAME.json`, guide Step 3), `params/af3.bin` (Step 1) and `db/` (Step 2). `alphafold3-predict`: the alignment's `output/$JOB_NAME/${JOB_NAME}_data.json` (Step 4) and `params/af3.bin`, so it stops before a GPU is used. Predict doesn't check `db/`: with `--run_data_pipeline=false` it never opens it, and the alignment's output being there already shows the databases were. Files are tested with `-f` and `db/` with `-d`; whether the databases are complete is not checked (a half-finished download passes, and the known `FileNotFoundError` entries explain what it then fails on) |
| The message | `AlphaFold3 cannot start yet: <what> is missing (<full path>): <the guide's step>`; for the weights it says they are requested from Google DeepMind, the researcher's to do. An empty `$WORKDIR` (no `storage.workdir` in the site config) says so and stops, so it is never reported as `/alphafold3/...` missing and sends nobody to request weights |
| Name in one place | `JOB_NAME=input` on the command's first line replaces the file name that was repeated in the check and the run; editing it on the Start a job page or in the file changes both |
| Known error | `af3-setup-incomplete`, pattern `AlphaFold3 cannot start yet:`, in the bioinformatics pack with the guide's Steps 1 to 4 as its source (tag `docs`). The cause and fix are general (the log line names the item), so one entry covers every message |
| Only the researcher's folder | Nothing reads or writes the project's `alphafold3/` folder: the paths are under `$WORKDIR`, and the checks only read |
| Testing the commands | The pack tests run each template's real command in bash against a temporary `$WORKDIR`, with a stub `python` and a stand-in for `/app/alphafold` (the test asserts the command still contains `cd /app/alphafold && python run_alphafold.py`) |
| A submit error on the Start a job page | A failed submit shows beside the Submit button ("It wasn't submitted", the server's words and its fix), not in the form card above the cost, where it was easy to miss. A failed check still shows beside the Check button. Changing a field, or checking again, drops a submit error: it described the job as it was. The reason typed stays, so the button can be pressed again |

## Implementation decisions (2026-10-27, the dashboard's "Start from a template")

| Topic | Decision |
| --- | --- |
| What the page does | All three steps, at the user's choice: pick and copy or save the spec; fill in the usual fields and see the cost and whether it waits for approval; submit |
| Same rules as the command line | The preview runs `submit`'s own checks (`_checked`: the spec, the adapter's dry run) and sends and records nothing. Submitting calls `actions.submit` with a required reason, recorded with source `ui`; past the approval limits it becomes a request, approved on Your work with the system dialog |
| Fields | Name, command (one shell line, run with `bash -c`), image (into the site's scheduler block, only when changed), GPUs (a number, a fraction or a preset), CPUs, memory, expected hours; the rest of the spec stays the template's. The saved file keeps the template's comment block |
| Notes | A template's comment block, as paragraphs, without its "edit it, then hpcnav submit THIS-FILE" line, which is for a terminal |
| Stale costs | Changing a field after a check hides the cost and the submit button until it is checked again |

## Implementation decisions (2026-10-27, queued transfers and the doctor's storage checks)

| Topic | Decision |
| --- | --- |
| Asking once | `hpcnav move start ID --after JOB` is the same approval request as a plain start, its summary ending "once JOB finishes" and its reasons saying it then starts without asking again. A job that already finished or ended otherwise is refused at the request |
| Waiting | Approved, the transfer is `queued` (a new state, store version 5; the job kept in the plan as id and name). `run_queued` starts it as approved once the job reads `finished`: each collector round while `hpcnav serve` runs, and in `hpcnav sync`. Nothing starts while neither runs |
| When the job ends otherwise | Failed, stopped or no longer listed: the transfer goes back to `planned`, its result saying why, and a `transfer_failed` alert. A cluster that can't be read (VPN off) leaves it queued for the next round |
| Routes with the researcher's steps | An sftp copy queued behind a job becomes `started` (theirs to run) when the job finishes, with a new `transfer_ready` alert linking to the Data page |
| Cancelling | `hpcnav move cancel ID` puts a queued transfer back to planned, without approval (it sends nothing). A request still waiting is declined as before |
| Storage measured, not guessed | The measurement job (`hpcnav space`, the collector's daily one) also runs `df` on `storage.mount` (mounted = that path is its own file system in the job) and notes a missing `storage.workdir`. Read-only |
| Doctor stays fast | Plain `hpcnav doctor` (and the dashboard's run) reads the last measurement: "Storage in jobs" and "Free space", or lists them as skipped when nothing was measured yet. `hpcnav doctor --storage` measures now in a free CPU job (about a minute), only where the site config says CPU jobs are free; agent settings ask before it. Free space warns under 10 % and fails under 2 % |

## Implementation decisions (2026-10-26, WP2.8 domain packs, bioinformatics first)

| Topic | Decision |
| --- | --- |
| Format | `domains/<name>/` (bundled) or a package's folder named by `DOMAIN_DIR` (`hpcnav.domains` entry point): `domain.yaml` (name, title, about, owners, `plugin_api`, and each template with its source), `templates/*.yaml`, `profiles.yaml`, `errors.yaml` (the site pack's format), `glossary.yaml`, `images.yaml`, `readers.yaml`, `agent.md`, `README.md`. Pydantic models in `hpcnav.domains`; one generated JSON Schema per file in `schema/domain/v1/` |
| No rules in a pack | The loader refuses any other file in the folder, and any unknown key (models forbid extras), so a pack can't carry approvals, limits or blocked commands. Templates must be valid job specs and still go through `hpcnav submit` and its limits |
| Turned on per user | `domains: [...]` in `~/.hpcnav/config.yaml` (new), changed by `hpcnav domain on/off NAME` or the dashboard's Settings. `domains_suggested` in a site config (Apollo: bioinformatics) is shown by `hpcnav site add`, `domain list` and Settings, never switched on |
| What a pack changes | Templates (`hpcnav new-job domain/name`), known errors (after the site's, before the generic ones), tool profiles in the verdicts, progress readers in the event sync, glossary terms on the dashboard (from the session), and a section in the agent files (`hpcnav agent-files`; `--no-domains` for the committed `agent-settings/`). Nothing else |
| Tool profiles | A job's tool is found from its submitted spec's `labels.tool` (the profile id), else its image, else its command (spec or run record). Within a confirmed (`observed` or `confirmed`) profile's busy and memory ranges, a verdict becomes `working_well` with `evidence.profile.applied` and the title "As expected for <tool>", so no attention item and no efficiency alert; with `fraction_enough` and a whole GPU it suggests a fraction. An `inferred` profile, or use outside the range, is noted in the evidence only. An idle GPU or one held while stuck starting is never "as expected". The event schema is unchanged (no new verdict name) |
| Progress readers | Reviewed code in `hpcnav.readers` (Nextflow trace: tasks done per sample, a retried task counted once; Dorado summary: reads per barcode), registered under `hpcnav.progress_readers` in hpcnav's own `pyproject.toml`. A pack's `readers.yaml` names the reader, the tool and file patterns inside the job's working folder (no `**`, no `..`). This differs from the plan's `readers/` folder inside the pack: code ships as a package, not as data |
| Reading the files | For jobs submitted through HPC Navigator in the last two days (at most 8), the newest regular file matching a pattern inside the job's `workdir`, at most 4 MB, links out of the folder not followed: read here where the folder is readable, otherwise by the same throwaway check job as the event files (`pod_sync.py`, data sent back compressed). A `progress` event (with `groups`, `tool`, `reader`) is stored only when it changed. Restricted mode shows groups as "sample 1", "sample 2" |
| `hpcnav.known_errors` | Read at last: a plugin named after a domain turned on or a configured site is loaded (`KNOWN_ERRORS`, the site pack's format); others are never imported |
| The bioinformatics pack | Templates: Nextflow in one job (local executor), Dorado basecalling, AlphaFold3 in two steps (from the onboarding guide: CPU search, then a 0.1 GPU prediction), ColabFold, scvi-tools. Six tool profiles, all `inferred` until measured in the pilot; known errors from the AlphaFold3 guide and Nextflow's docs and source; a glossary; images with tags checked in their registries on 2026-10-26, not yet tested on Apollo; agent knowledge (one job per pipeline run, GPU only where it pays, no sample names in job names, no sequences to outside services without a yes, licensed weights stay the researcher's) |
| Not built yet | The dashboard's "Start from a template" (it doesn't exist yet; templates are in `hpcnav new-job`); tested images (Stage 3); measured profiles (the pilot) |

## Implementation decisions (2026-10-26, WP2.7 part 3: local plugins)

| Topic | Decision |
| --- | --- |
| What a plugin is | `~/.hpcnav/plugins/<name>.py` with `plugin_api = 1` and `register(r)`, calling `r.read_command(name, function, help)` and `r.extension_key(family=..., key=..., about=..., value_schema=..., flag=..., example=...)`. `hpcnav.plugin_api` is the only HPC Navigator module it may import |
| Turning one on | `hpcnav plugins enable NAME` is an approval request (0 GPUs, 0 GPU-hours, the system dialog), whose text lists what it adds; approving records name, sha256, commands and job settings in `~/.hpcnav/plugins.yaml`, if the file is still the one inspected. `disable` needs no approval and keeps the file |
| Read, not run, before the yes | `localplugins.inspect` reads the source with `ast`: names, help texts and job settings must be literals. At run time the registrar accepts only the approved command names |
| Running | `hpcnav local COMMAND [ARGS]` (a read command, recorded like the others): the plugin is loaded only if its sha256 still matches and the source check still passes, then the command gets a `ReadContext` of plain copies: `site`, `jobs()`, `job(name)`, `logs(name, tail)`, never the adapter, store or actions |
| Job settings | Kept as data at the approval and merged into every adapter's `added_keys` for its family (nothing imported), under the same rules as an `extension_key` data addition; a key for another scheduler is refused |
| Refusals | Imports of `hpcnav.*` (but `plugin_api`), `subprocess`, `shutil`, `ctypes`, `importlib`, `multiprocessing`, `pickle` and similar; calls to `exec`, `eval`, `compile`, `__import__`, `setattr`, `globals`; attributes that delete, write, rename, kill or spawn (`os.system`, `.unlink`, `.write_text`, `os.remove`, `.exec*`, `sys.modules` ...); `open()` for writing; command names with acting or deleting words or the name of an hpcnav command. Everyday `str.replace` and `list.remove` stay allowed |
| Limits, said plainly | Plugin code runs as the researcher, so these checks are a guardrail against a draft that oversteps, not a sandbox against code written to evade them. The firm parts are the opt-in approval, the hash and what HPC Navigator hands a command |
| Agent apps | `plugins list` and `local` are read commands (allowed); `plugins enable` and `disable` ask |

## Implementation decisions (2026-10-26, WP2.7 part 2: data additions)

| Topic | Decision |
| --- | --- |
| One file per addition | `addition.yaml` in a work folder named after it (`~/.hpcnav/adapt/<site>/<name>/`), with `schema`, `kind`, `name` (a letter first, so never a dialect's version), `about` and the kind's fields. Pydantic models in `hpcnav.adapt.additions` are the source; `schema/addition/v1/addition.schema.json` is generated from them and a test keeps it in step |
| Where approved ones go | `~/.hpcnav/overrides/<site>/additions/<name>.yaml`, recorded in the same `applied.json` with their kind; undo moves the file to `undone/`. Read at load: known errors and facts by `site_pack` (a local entry replaces the same id; its source note says "added locally"), templates by `actions.templates`/`new_job` (`hpcnav new-job --site`), GPU presets and transfer settings by `configured_sites` (an overlay on the researcher's config, which stays as they wrote it), job settings by every adapter (`added_keys`, merged into the extension schema; `extension_flags` adds them to the submit command, each value one argv item) |
| What each test checks | Known error: its pattern explains every example line given and none of a few ordinary lines; an inferred source is noted (it stays hidden until confirmed). Template: a dry-run submit through the adapter, and whether submitting would wait for approval. GPU preset: an amount the cluster can give (fractions only where supported). Transfer: only remotes the config has. Job setting: the example fits its value schema, a dry run puts the flag in the command, then where CPU-only jobs are free one CPU-only job submitted with it and stopped |
| The protected core, for additions | No `approvals`, `blocked_commands` or `transfer.remotes.*.roots` anywhere (checked before the schema, for a clear message); no new remote (its roots are the researcher's to set); a job setting's flag holds only flags and `{value}`, none of the words for GPUs, commands, storage, privileges, hosts, environment, secrets, acting or deleting, and no flag the adapter sets itself or its released dialects use (`reserved_flags`); its key isn't one of the adapter's own. "deletion" joined the deleting words |
| Sharing | Known errors and facts are appended to the site pack's file, templates go to `templates/jobs/`, presets and job settings to `sites/<site>/proposed/` for a maintainer to fold in; transfer settings are never shared (they hold the researcher's hosts and user names) |

## Implementation decisions (2026-10-26, WP2.7 part 1: adapting to a cluster change)

| Topic | Decision |
| --- | --- |
| Where dialects live | The dialect loader and `DialectAdapter` moved from `adapters/_dialect.py` into core (`hpcnav.dialects`): they name no scheduler, and core's adapt code needs them. The dialect schema is a contract beside the others: `schema/dialect/v1/dialect.schema.json`, its state and capability lists checked against the code by a test |
| Local overrides | `~/.hpcnav/overrides/<site>/dialects/*.yaml`, loaded before the bundled ones (same name replaces, a new name adds a version); one that doesn't load is left out. `applied.json` beside it records what, when, from which released dialect, and the approved summary. Undo moves the file to `undone/` |
| Acting off for an unknown version | For a version with no dialect, reading uses the nearest older dialect with a warning, and `can_submit`/`can_stop` are off. Before every submit or stop the version is read again (at most every 10 minutes), so an upgrade since the site config was written can't slip through; a version that can't be read refuses to act |
| What counts as drift | A version with no dialect; a field every workload has (name, phase) that no alternative finds; a raw state the dialect doesn't map; a failed read no error pattern explains. Adapters note these in `adapter.drift` (neutral words only); the collector (each round, the version hourly), doctor ("Cluster changes" check) and `adapt start` keep them in the store; fields, states and errors not met again for 2 days drop off. One `cluster_changed` alert per site, linking to "Cluster changes" on Cluster status |
| Recording | `hpcnav site record` runs the adapter's fixed read-only commands (Run:ai: version, whoami, projects, project usage, both lists, and up to 8 describes of the researcher's own workloads, one per phase first), never logs. Names go through one scrubber: the user, every visible project, workload and node names, emails, addresses, hosts, UUIDs and tokens get one placeholder each, the same in every file, so the recording replays; strings over 1,000 characters are left out. If the privacy test's patterns still match, nothing is written |
| The candidate | `adapt start` copies the dialect in use, comments and all, renamed for the new version, into the work folder with `TASK.md` for the agent. The agent edits that file only |
| Testing | Schema; the protected core (below); the shared contract suite on the recordings (a new `Harness.acting` flag skips submit, which recordings can't do); every recorded workload read with no unknown field or state; then, only if all pass and CPU-only jobs are free, one CPU-only job (`adapt-check`, a sleep) submitted through `hpcnav.actions` with the candidate and stopped once listed. `test.json` keeps the candidate's sha256 |
| Applying | `adapt apply` is an approval request like any other (0 GPUs, 0 GPU-hours to repeat, the test summary as its text). Approving checks again that the file is the one tested and still passes the protected-core checks. Without a live acting test the dialect is installed with acting off. A running dashboard reopens its adapter when the override folder changes |
| The protected core, for dialects | Compared with the released (bundled) dialect it grew from, never a local one: no command may gain a deleting word; a reading command may not gain an acting word; an acting command (each adapter lists them: Run:ai `submit`, `submit_check`, `suspend_training`, `suspend_workspace`) must keep its word and gain no other acting word; `can_submit`/`can_stop` may not turn on where the released dialect has them off. For any data file: no `approvals`, `blocked_commands` or `transfer.remotes.*.roots` |
| Sharing | `adapt share --repo PATH` writes the tested dialect and recordings into branch `adapt/<site>-<family>-<version>` through a temporary git worktree; never pushes. The commit says what is left for a person: the contract test's expected states, and verification on the cluster |
| Changed from the plan | The round-trip test uses the Run:ai replay stub with a stand-in "2.26" (phase renamed, a new state, real-looking names) rather than the fake Slurm-shaped "23.12": the fake adapter has no recordings to replay. `adapt undo [DIALECT]` names the dialect to stop using instead of `--to VERSION` |

## Implementation decisions (2026-10-24, one feed of the agent and the cluster)

| Topic | Decision |
| --- | --- |
| Why | Following an agent's work on a cluster is hard: commands scroll past in the chat and jobs run out of sight. The user asked for one place to see what the agent and the cluster do, not the agent alone |
| The page | "Agent and cluster activity" (`/activity`, "Activity" in the menu): what waits for approval, the jobs agents started with "stop everything", and one feed, newest first, grouped by day |
| What the feed holds | The agent's commands (with the reason given, the GPU-hour estimate and the result), approval requests, approvals and declines, the cluster's job events (state changes, restarts, checkpoints, verdicts, guards, exits), alerts and transfer checks. Each entry says who: the agent app, you, the cluster or HPC Navigator, and links to the page that explains it. HPC Navigator's own check jobs are left out, as everywhere |
| Said once | A request waiting for approval appears once, as the request, with the agent's reason and cost (not also as the command and the alert); an approval or decline appears as the approval, not also as the command; an alert doesn't repeat its job's name |
| Filters | By agent app: its commands, its requests and what happened to the jobs it started (`-`: what wasn't an agent's); by job |
| Where it lives | `queries.activity_feed`, served by `GET /api/activity` (`feed`, `jobs`; new `job` filter), so an agent could read the same feed; live through the stream like every page. The store reads several event kinds in one query, and same-second events keep the order they were stored in |

## Decided 2026-10-24: domain packs (WP2.8, design doc D-17)

| Topic | Decision |
| --- | --- |
| What | A domain pack per field of research, beside the site packs: job templates, tool profiles, known errors, progress readers, agent knowledge, glossary, image suggestions |
| Who turns it on | Each researcher, in their own config; a site may suggest defaults, never switch them on |
| Data and code | Everything but progress readers is data with a source tag per entry, contributed like a site pack (owners per domain folder); progress readers are code, by review. A researcher's own additions use WP2.7's approve-once flow |
| Tool profiles | Measured on the cluster (pilot) or confirmed before they change a verdict; inferred ones are shown only. A job within its tool's range reads "as expected" and raises no efficiency alert |
| Limits | Knowledge and starting points only: no pack can change the protected safety core; templates still pass the approval limits; logs and traces are read as data |
| Order | Bioinformatics first, with the pilot users; then machine learning (training, batch inference), materials science, simulation, as users ask. Model serving stays a non-goal |

## Decided 2026-10-24: self-adaptation (WP2.7, design doc D-15)

| Topic | Decision |
| --- | --- |
| Goal | Changing HPC Navigator is as easy for a researcher as saying yes to their agent (the user, 2026-10-24) |
| Cluster changes | Detected (version, unreadable fields, unknown states) and raised as an alert; the agent drafts a new dialect from fresh read-only recordings; the shared tests and a free CPU test job check it; one approval with the system dialog applies it as a local override that one command undoes; offered upstream as a pull request. Until approved, reading uses the nearest dialect with a warning and acting is off for the new version |
| Requests it can't do yet | A one-off: the agent does it within the app's settings. A data addition (extension key, known error, template, preset, fact, route settings): the same approve-once flow. New code: a reviewed pull request; local plugins may add read-only commands and job settings only |
| Protected safety core | Approvals and their dialog, approval and rate limits, the stop rule, no deletes, transfer roots and checksums, blocked scheduler commands, restricted mode, the append-only record: no self-adaptation, override or plugin can change them; only a reviewed release. The researcher may still edit their own site config by hand |
| No AI inside | HPC Navigator notices, records, tests, applies and undoes; the researcher's agent does the drafting |

## Implementation decisions (2026-10-23, WP2.3 data mover, sftp and downloads first)

| Topic | Decision |
| --- | --- |
| Endpoints | `local:PATH`, `cluster:PATH` (relative under `storage.workdir`; absolute only under it or `storage.mount`), `<remote>:PATH` for a store the site config lists under the new `transfer.remotes` (only under that remote's `roots`), and `https://` for public downloads (plain http refused). Every path is normalised and refused if it leaves its root |
| Routes | Plugins in `hpcnav.transfer_routes` (core: `sftp`, `in_pod_download`, `globus`); the site's `transfer_routes` order decides, the first that fits is used, and the plan says why the others didn't. `globus` fits only once `transfer.globus.collections` names both ends (Apollo's wait on platform question 5); `copyparty_workspace` isn't built (last resort) |
| sftp | Steps for the researcher to type in the site's data-transfer CPU workspace (`transfer.workspace`): `mkdir -p` and `cd`, `sftp -r USER@HOST:SRC .` (or `put -r` back), and `reget`/`reput` to resume (unverified against RDS). HPC Navigator never types or stores a password or key. Apollo's RDS host is left for the researcher to fill in: committed site files carry no university host names (the fixture privacy check); the guide's "transfer data" page names it |
| Downloads | In a free CPU job: an existing file is never replaced; the publisher's `--sha256` is required unless `--unchecked`; a file that doesn't match is kept as `<name>.mismatch`, never deleted. A download still running when the job's wait ends is finished by `hpcnav move check`, from the job's log |
| Manifests | The onboarding guide's `manifest.py` v1 format (path, size, sha256, sorted, NFC) and digest, so either tool reads the other's. One standard-library builder (`mover/_builder.py`, Python 3.9) runs here and, sent as text, inside a free CPU job to list the cluster's side; its last line `# end files=N ...` shows a listing arrived whole. The source's manifest is built at plan time where it is readable (here, or by a check job for the cluster); for a remote store, with `hpcnav move manifest` where it is mounted, given by `--manifest` |
| Approval | `hpcnav move start` always waits for approval (0 GPUs, 0 GPU-hours to repeat), as the guide's scripts need `--yes`; approving runs a download, or hands the researcher the sftp steps; declining marks the transfer declined |
| Checking | `hpcnav move check ID [--at FOLDER]` compares the copy with the source's manifest (sha256 when both have it, else sizes), writes `transfer.done` (checksum `match` or `mismatch`), and a mismatch raises the `transfer_failed` alert |
| Records | A `transfers` table (store version 4) with the plan's steps, sizes and result; the manifest as a file under `~/.hpcnav/transfers/`; `transfer.progress` events as it moves on |
| Room | `hpcnav space`: `du -xk -d 2` (with `timeout` where it exists) and `df` on the researcher's folder in a free CPU job, measured on request and once a day while `hpcnav serve` runs, only where CPU-only jobs are free |
| Dashboard | A Data page: the room per site (free of total, the largest folders, Measure now) and each transfer with its state, steps, notes and check result (Check the copy). Restricted mode hides the paths, sources and destinations, and notes |
| Not yet | Queued transfers ("start when job X finishes"); running Globus transfers from here; copyparty |

## Implementation decisions (2026-10-23, WP2.6 access, allocations and usage history)

| Topic | Decision |
| --- | --- |
| The access page | `sites/<name>/pack/access.md`: YAML front matter for what code reads (`rounds` with opening and closing dates, `contacts`, each with a source like every pack entry), then Markdown for people and agents, each fact marked with its source in the text. `sites/_template/pack/access.md` is the empty form; questions 2 and 9 in `questions.md` are the ones to ask the site |
| Apollo's | Written from the onboarding guide (commit `50290a1`): access per DashR project, the four steps, the provisioner, the warnings, signing in; fee-for-service with billing codes, a subsidised rate and a free tier per Chief Investigator; **no allocation rounds** (none are described), so its round alert never fires; storage. Fraction charging stays *inferred* until S-6 |
| Who reads it | `hpcnav access` (text or JSON), Cluster status (contacts, rounds, and the page itself through a small Markdown renderer that builds React elements, never HTML, and links only http(s) URLs), and the agent guide, which points agents to it |
| Round closing soon | An alert 4 weeks before a round closes, only for rounds whose source may drive behaviour (an inferred date is shown, marked "not confirmed yet", and never alerted on) |
| Usage history | `SiteView.usage_history()`: by month, jobs (finished, failed), GPU-hours as allocated and as whole GPUs, how busy the GPUs were (the mean of recorded GPU samples, with their count), and each job's run record; `hpcnav report usage --for-application` (text with a one-paragraph summary, `--csv`, `--json` with the records) and `GET /api/report/usage.csv`, linked from Your work |
| Not here yet | Splitting the onboarding guide's `APOLLO_AGENT_GUIDE.md` and apollo-gpu skill into the generic part and the site pack, and `build_claude_skills.sh` building both: those changes belong in the onboarding-guide repository, through a fork and a pull request, after the user agrees |

## Implementation decisions (2026-10-23, WP2.4 alerts)

| Topic | Decision |
| --- | --- |
| Where the rules are | `hpcnav.alerts`, checked on every collector round (`hpcnav serve`) and by `hpcnav alerts`. Most triggers are the "Needs your attention" items (`SiteView.attention`), so the list and the alerts never disagree |
| One message per problem | An `alerts` table (store version 3) with one open row per (site, rule, subject), enforced by a partial unique index; a row opens once its condition has held for the rule's minimum age (idle GPU 30 min, low efficiency 20 min and only after a job's first 10), and closes when the condition clears. A rule not checked in a round (the allocation forecast, read hourly) keeps its alerts as they are |
| Rules | Crash loop from the second restart, a guard fired, stuck start, job finished or failed (24 h), idle GPU, low efficiency, stale checkpoint, approval waiting, maintenance within 48 h with no checkpoint on a running GPU job, allocation running out within 4 weeks, transfer failed or checksums mismatched (for WP2.3). "An allocation round closing soon" waits for the site pack's dates (WP2.6). With advice off, the efficiency alerts are not raised |
| Channels | The in-app list (the Alerts page, with an open count in the navigation) always; browser notifications when turned on in Settings (the browser's own permission asked first), offered by the server through the live stream unless it is the researcher's quiet hours. Each opening writes `alert.sent` per channel (`alert_id`, `title`, `link` added to its payload, additive). Email only if the platform team allows a relay; Teams in Stage 3 |
| Settings | Rules on or off, browser notifications and quiet hours (local time, may wrap past midnight), kept with the other preferences; `PUT /api/settings` refuses unknown rules and times that aren't `HH:MM` |
| Order | Approvals first (they need a decision), then by severity, newest first; cleared ones from the last day below |

## Implementation decisions (2026-10-23, WP2.2 approvals and agent activity in the dashboard)

| Topic | Decision |
| --- | --- |
| Approving in the dashboard | **Provisional, to confirm with the user:** in laptop mode the dashboard's Approve shows the same system dialog as `hpcnav approve` (the server runs on the researcher's Mac), recorded with `via: dashboard`. The passkey (WebAuthn) the design names is kept for workspace mode (after S-3), where the browser and the server are on different machines; it needs a dependency for signature checks. A page or a script calling the API still can't approve by itself: the CSRF token gates the call, the dialog gates the approval |
| Where requests show | At the top of "Needs your attention" on Your work, and on a new Agent activity page; each says what, why it waits, which agent asked and its reason, and when it expires. Approve sends the numbers the page showed; Decline needs no dialog |
| Agent activity | `GET /api/activity`: every `agent.action` of the last 7 days (up to 90) with reason, GPU-hour estimate and result, filtered by agent app (or "typed by you") and session; the approvals, waiting and decided, with how each was approved. The page says plainly that raw scheduler commands don't show there |
| Stop everything my agent started | Lists the running or waiting jobs agents submitted through HPC Navigator (last 30 days), asks to confirm in the page, then stops each; `POST /api/agent-jobs/stop` refuses any job not on that list, so it never reaches a job a person submitted or one submitted some other way. A browser confirmation, not the system dialog: stopping only ever frees GPUs, and the same agent could stop its own jobs without approval anyway |
| What your agent did today | Now shows each command's job, result in words ("waiting for your approval") and reason, and links to Agent activity |

## Implementation decisions (2026-10-23, WP2.1 commands that act)

| Topic | Decision |
| --- | --- |
| Where the rules are | `hpcnav.actions`: submit, rerun, stop, suspend, extend, approve, decline and new-job. The commands (`cli/act.py`) only parse options and print; each action records its own `agent.action` (refusals and failures too), so the dashboard gets the same rules and the same record |
| Unique names | `<spec name>-<MMDD>-<HHMM>-<4 hex>` in UTC, at most 63 characters; names starting `hpcnav-` are refused, as they are kept for HPC Navigator's own check jobs |
| Wrapping | Every submitted command runs under `hpcnav-run --expected-hours H` (the time cap at 1.5 x H), with `--log $WORKDIR/logs/hpcnav/<name>.log` and `HPCNAV_EVENTS_DIR`, `HPCNAV_WORKLOAD` and `HPCNAV_SITE` set, the storage folders filled in from the site config (schedulers don't expand `$VAR` in env values). What can't be filled in is said as a warning, not refused. Thread limits (`OMP_`, `MKL_`, `OPENBLAS_`, `NUMEXPR_NUM_THREADS`) follow the cores asked for; the spec's own env wins over them |
| Dry run first | `submit(spec, dry_run=True)` on the adapter (additive within plugin API 1) checks everything a real submit would, so a request never waits for approval only to be refused later (the 10,000-character cap, say) |
| When an action waits | More than the site's `approvals.max_gpus` (1) or `max_gpu_hours` (8); agents over the rate limits (`max_agent_submissions_per_hour` 10, `max_agent_gpu_jobs` 3: new, configurable site-config keys); going over a rate limit waits for approval rather than being refused, so the researcher can still say yes. People typing are not rate-limited; the GPU limits apply to everyone, since an agent that isn't detected looks like a person |
| Stop and suspend | Without approval only for a job the same agent app submitted through HPC Navigator (a person counts as "no agent", for jobs they typed). Anything else waits, holding the job's GPUs and 0 GPU-hours as the numbers to repeat |
| Extend | Only for jobs submitted through HPC Navigator (others have no `hpcnav-run` time cap known to it). The new total, GPUs x (expected + all extensions), is checked against the limits; the request's GPU-hours are the extra ones. The hours are written to `<events dir>/<job>/guard/extend_hours` (HPC Navigator's own file) by a throwaway check, which `hpcnav-run` reads each minute |
| Rerun | From the spec it was submitted with when HPC Navigator submitted it, else from its run record plus what the scheduler says it asked for (`--hours` then required). The adapter pins what the record says ran (`extension_from_record`: on Run:ai, the image by digest), and the notes say what may differ: code at another commit, other packages |
| Requests | Stored in the `approvals` table with the exact spec to submit; expire after 24 h; `hpcnav approve ID --gpus N --gpu-hours H` must repeat the summary's numbers (rounded as shown), then the system dialog. Approving does what was stored, recorded as the requesting agent's submission. Declining needs no dialog |
| What was submitted | A `submissions` table (store version 2) keeps each submitted spec on this machine, never in an event, as env values are the researcher's |
| Run:ai submit | `runai training standard submit NAME -p P -i IMAGE --run-as-user --backoff-limit 1` plus GPUs (`--gpu-devices-request`, or `--gpu-portion-request` for a fraction), CPU, memory, `--large-shm` (on by default for GPU jobs), node pools, excluded nodes, preemptibility, the PVC and `-e` variables; flags from runai-cli 2.25.28's help. The pod side is one line, base64 throughout, carrying a copy of `hpcnav-run` (comments removed, gzipped: about 5,000 characters) unpacked onto PATH. No auto-deletion for real jobs: their record is the researcher's. 2.24 stays read-only |
| Run:ai stop | Suspend (`runai training standard suspend`, `runai workspace suspend`): the GPUs are freed and the workload, its logs and history kept; deleting stays the researcher's step. The extension's `fraction` key from the plan is not used: a fraction is the neutral `gpu: 0.5` |
| Approval dialog | macOS LocalAuthentication's device-owner policy (Touch ID, or the account password), through PyObjC, loaded only when approving. Other systems refuse with a message until polkit or Windows Hello is chosen (§13) or the dashboard's passkey approval exists |
| Templates | `templates/jobs/pytorch-hf.yaml` (PyTorch with Hugging Face on an NGC image) and `cpu-check.yaml` (a free CPU check); the bioinformatics template waits for the pilot users' choice. `templates/` and `wrappers/` are bundled in the `hpcnav` wheel |

## Implementation decisions (2026-10-23, WP1.9 packaging)

| Topic | Decision |
| --- | --- |
| Shared folders in the wheel | A hatch build hook per package, not `force-include`: built from the repository, the sdist carries copies under `_repo/`; the wheel takes the root's or the sdist's copies. One master copy stays at the repository root |
| Web pages | Bundled into `hpcnav/server/static/` from `web/dist/`. A wheel without them still builds (and says how to build the pages); the release script makes that an error. Researchers never need Node |
| `hpcnav-run` | Shipped as a script in the `hpcnav-job` wheel, so `pip install hpcnav-job` puts it on the job's PATH; copying it by hand still works for images without pip |
| Short site commands | `hpcnav site alias NAME` makes a link named the site's `command_alias` next to `hpcnav`, on request only; it never replaces or removes a file that isn't its own link, and refuses when another command of that name is on the PATH. Under the alias, `--site` is added only to commands that take it |
| Until publication | Install from the built wheel (`uv tool install dist/hpcnav-*.whl`); the repository is private and no package index is chosen (§13) |

## Implementation decisions (2026-10-23, project quota and use)

| Topic | Decision |
| --- | --- |
| What is shown | Each configured project's GPU quota, what the project has in use now (GPUs, CPU cores, memory) and the scheduler's own 24 h, 7 d and 30 d averages, on Cluster status; one pill ("Project X: 0 of 8 GPUs in use") in the Your work strip. Free GPUs on the cluster are not shown and the page says why: a researcher's account can't list nodes or node pools (spike S-2) |
| Whose figures | The whole project's, colleagues included, and said so on the page (`shared`). On Run:ai the project is shared; the fake Slurm cluster counts the researcher's own jobs in the account |
| Interface | A new capability flag `can_read_quota` and `project_usage()` returning neutral `ProjectUsage` models (additive within plugin API 1); in the contract suite. Run:ai 2.25 only (`project list --json --raw`); 2.24 unknown, so off. The fake cluster answers `sacctmgr -nP show assoc format=account,grptres` (`gres/gpu=N`) |
| Run:ai figures | In use summed over `status.nodePoolQuotaStatuses[].allocated` (CPU in millicores, memory in MB: checked against the running workloads, 2026-10-23); the project-level `status.quotaStatus` is not used, as it showed a GPU in use when no workload held one |
| How often | Read at most every 5 minutes (stored in the settings table); a failed read keeps the last figures and says why |
| Agents | `hpcnav allocation` adds the same line per project, and `projects` in its JSON |
| HPC Navigator's own check jobs | Named `hpcnav-<purpose>-<HHMMSS>-<6 digits>` by the adapter; left out where the job list is read for the views (`SiteView.refresh`), so they appear in no list, count in no week's numbers, and their end doesn't call for another sync (which would have repeated every 10 minutes); also left out of `what-changed`. Doctor's leftover check still sees them. Researchers' own jobs whose names start `hpcnav-` stay |

## Implementation decisions (2026-10-23, WP1.8 web UI)

| Topic | Decision |
| --- | --- |
| Views | Four, as Stage 1 asks: "Your work" (`/`), job detail (`/jobs/{site}/{id}`), cluster status (`/status`, including the latest health check and "run it now"), settings (`/settings`, including the theme). The server already sends `index.html` for every page path |
| Few moving parts | No router, data-fetching or chart library: a 40-line router over `history`, a `useApi` hook (keeps what is shown while reloading; a failed reload keeps the data and reports the problem), and a hand-drawn SVG line chart. React is the only runtime dependency |
| Live updates | One `EventSource` on `/api/stream`; each `event` or `freshness` message (settled for a second) makes every view load again quietly. The header says "Updating live", "Connecting…" or "Not updating: start hpcnav serve again" |
| Verdicts in lists | The collector's loop now assesses active jobs each round and stores a verdict when it changes (or every 30 min), so the jobs table and "needs your attention" show low efficiency without anyone running `hpcnav verdict` (`SiteView.update_verdicts`) |
| Timeline | A state change the scheduler's own start and end times already show is left out, and the same sentence twice in a row (from two sources) is shown once |
| Signals | Every tone (good, warning, problem, info, quiet) has its own icon shape and goes with a word; light and dark tokens are each chosen, text 4.5:1 and icons 3:1 on every surface (checked with a script). Forced-colours mode keeps the shapes |
| Terms that stay | fraction, preemption, PVC, checkpoint: the first mention in a server sentence becomes a button with the definition as its description, shown on hover (CSS), focus or tap, closed with Escape (WCAG 1.4.13) |
| Chart | One measure per chart (GPU busy, GPU memory), 0–100 %, a 2 px line, a crosshair that snaps to the nearest sample; the chart is a slider, so the arrow keys read each sample; every chart has "Show as a table" |
| CSP | Nothing inline: no `style` attributes, no inline scripts; the theme is applied by `main.tsx` from `localStorage` (the only thing kept in the browser) |
| Errors and empty states | The server's error and its fix are shown as they are; a network failure says the dashboard isn't answering and to start `hpcnav serve` again; no raw exceptions. Empty states invite the next step (add your cluster, start your first job, register an environment) |
| Several sites | A site column and filter appear only when the session says `multi_site` |
| Logs | Loaded only when asked (Run:ai's log call can take 30 s), except for a failed or restarting job; shown as text, with known errors and their fixes above |
| Test fixtures | `tools/demo_site.py` builds a throwaway home with the fake cluster (one job per state) plus in-job events; `record` writes the API's answers to `web/src/fixtures/` for the unit tests, and a Python test fails when they no longer fit the API's models. `serve` runs the real dashboard on it: the Playwright tests use it, so the CSP and the server's routes are tested too |
| Accessibility tests | axe-core's structural rules run in the unit tests (jsdom); the Playwright tests add colour contrast in both themes, the keyboard path, a phone-width check and the CSV download. axe-core is a dev dependency (it already came with `@axe-core/playwright`) |

## Implementation decisions (2026-10-20, the collector)

| Topic | Decision |
| --- | --- |
| How events reach the laptop | A free CPU-only check job runs `collector/pod_sync.py` on the cluster: it prints the new complete lines of every `*.jsonl` under `storage.events_dir` since the offsets it is given, and reads nothing else. Where that folder is readable here (a workspace with the PVC, a login node), it is read directly instead |
| Cleaning up check jobs | Submitted with `--auto-deletion-time-after-completion 10m` (verified on Apollo with 3m), so Run:ai removes them; HPC Navigator never deletes a workload. A job that doesn't finish in time is left in place and reported, with the step to delete it being the researcher's. On Run:ai 2.24 (no such flag) finished check jobs stay listed, and doctor's leftover check reports them |
| Check job shape | CPU only by construction (no GPU flag; the replay stub refuses one), 1 CPU and 2G, `--backoff-limit 1`, the project's PVC mounted, `WORKDIR` and `MOUNT` set; the script base64-encoded in a one-line wrapper that always exits 0 and prints `[hpcnav] exit N` last; refused before submitting if over 9,500 characters. Named `hpcnav-<purpose>-<time>-<random>` |
| Offsets | Kept in `ingest_offsets` under `pvc:<relative path>`. They are a saving only: event ids make a re-read harmless, so offsets that don't fit in the command (4,000 characters, compressed) are left out, oldest first. Files unchanged since 15 minutes before the last good sync are skipped. At most 2 MB per job; `more` asks for another soon |
| Site of in-job events | Events whose site is `local` (no `HPCNAV_SITE` in the job) are filed under the site whose storage they were read from |
| Site config (additive, `hpcnav.site/1`) | `storage.claim`, `storage.mount`, `storage.workdir` (the values the job needs) and `scheduler.check_image` (needs bash and python3; Apollo: NGC PyTorch 25.06, cached on the nodes) |
| Schedule | While `hpcnav serve` runs: job lists every 30 s with a job active, every 5 min otherwise; event sync every 10 min while a job is active or one has ended since the last good sync; doubling back-off on errors up to an hour. One thread per site. `hpcnav sync` and `POST /api/sync` sync now |
| Agents | `hpcnav sync` is in the "ask first" list of the agent settings: it starts a job on the cluster, free as it is |
| Not built yet | Merging a finished job's files into one, and removing HPC Navigator's own old files after 90 days (both write or delete on the PVC: to settle with the user first); doctor's free-space check through the same helper |

## Implementation decisions (2026-10-20, WP1.7 API server)

| Topic | Decision |
| --- | --- |
| Shared queries | Allocation, methods paragraph, log tail, GPU-hours report, attention items, week numbers, typical wait, timeline and maintenance safety moved into `hpcnav.queries`; the read commands and the API both call them. Doctor's run moved into `hpcnav.doctor.run_configured` |
| Record-only mode | `advice` off (a stored preference, `prefs` in the settings table) hides verdicts and suggestions in the dashboard **and** in the read commands (`jobs`, `status`, `verdict`, `what-changed`), so the pilot baseline isn't contaminated through the agent. Verdicts are still computed and stored |
| Restricted mode | The same preference makes paste mode restricted by default and hides file names and paths in the dashboard's text fields (log text, checkpoint paths, the run record, the methods paragraph). Job names are shown as they are |
| Security in laptop mode | Loopback only (`hpcnav serve` refuses other addresses); a Host check against DNS rebinding (421); `Sec-Fetch-Site: cross-site` refused on `/api`; a random CSRF token per server start, from `GET /api/session`, required as `X-HPCnav-CSRF` on every write, and writes from another origin refused; strict CSP, `frame-ancestors 'none'`, `no-store` on the API. No CORS. FastAPI's interactive docs are off (they load scripts from a CDN, which the CSP forbids) |
| Endpoints beyond the plan's list | `GET /api/session` (sites, preferences, CSRF token); `GET /api/jobs/{site}/{id}/logs` separate from the job view, because Run:ai's log call may retry for up to 30 s; `POST /api/doctor/run` (running checks writes results, so it is a POST); `GET /api/report/gpu-hours.csv` (the WP1.8 export) |
| Job list freshness | The server keeps each site's job list for 30 s (`server.live`), so page loads don't each poll the scheduler; a site that can't be reached keeps its last list, marked stale with the reason and fix. Until the collector exists, a refresh happens when a page or the stream asks |
| Live stream | `GET /api/stream`, server-sent events: `event` per newly stored event, with its store sequence number as the id (`Last-Event-ID` resumes), and `freshness` after each read of a cluster. Polls the store every 2 s; job-list reads follow the 30 s TTL. Verdict events are left out with advice off |
| OpenAPI schema and client | `schema/api/openapi.json` (API version `1`, not the package version), written by `tools/export_openapi.py`; `web/src/api/generated.ts` (types and one function per JSON endpoint) written from it by `tools/gen_web_client.py`, with `web/src/api/http.ts` by hand. Our own small generator because `openapi-typescript` needs TypeScript 5 and the web app uses 6; tests fail when either file drifts. `npm run gen:api` runs both |
| Answer fields | Every field of an answer is always present (null when unknown), and the schema marks them required, so the generated types are exact |
| Check now | `adapter.sample_gpu` (on Run:ai, `nvidia-smi` through `exec`: read-only), stored as `job.metrics`, then the job is assessed again. One sample rarely gives a verdict alone (3 samples over 5 minutes are needed); the page shows the sample |
| Attention items | Stuck starts, crash loops, failures in the last 24 h, guards that fired in the last 24 h, low efficiency and idle workspaces (advice on only), and a running job whose last checkpoint is over 2 h old. Ranked by GPU-hours at stake: so far for the first group, GPU x hours since the last checkpoint for the last. Five shown, the total given |
| Suspended workspaces' GPU-hours | Kept for an hour while the workspace stays suspended: found live, four suspended workspaces were described on every page load (4 s) |
| Dependencies | FastAPI 0.142.2, Starlette 1.7.0, uvicorn 0.54.0 (released before 2026-10-06), pinned in `uv.lock` without a global date cut-off; httpx for the test client |

## Implementation decisions (2026-10-20, first build session)

| Topic | Decision |
| --- | --- |
| Repository | `git init` in this folder; `main` holds the design doc and plan only; work happens on branches (first: `wp1-bootstrap`). Not pushed anywhere yet |
| Python versions | Development pinned to 3.12; `hpcnav` requires >= 3.11; `hpcnav-job` requires >= 3.9 and CI tests it on 3.9 |
| Build | Hatchling. `schema/` and `sites/` are the masters at the repository root and are copied into the wheel (`hpcnav/_bundled/`); `hpcnav.resources` finds them in either place. Wheels must be built from the source tree (`uv build --wheel`) until WP1.9 handles sdists |
| Command-line library | Click |
| Front-end lint | ESLint 9 with `typescript-eslint` (strict) and `jsx-a11y` (strict), replacing the `oxlint` the current Vite template ships, because the plan names ESLint and `jsx-a11y` does not support ESLint 10 yet |
| npm resolution | Dependencies resolved with `--before=2026-10-06`, and `create-vite@9.2.1`, to avoid packages released in the last two weeks |
| Apollo trust label | `draft`, not `community` as the plan's example shows: nobody has reviewed `sites/apollo/` yet |
| Neutral job states | waiting, starting, stuck_starting, running, restarting, paused, suspended, failed, finished, stopped, unknown (`hpcnav.states`) |
| Event `source` | Adds `collector` (PVC event sync and merging) to the plan's list |
| Site config | Adds to the plan's example: `scheduler.cli_paths`, `scheduler.ssh`, connection `none`, `gpu_presets`, `approvals.higher_max_*`, `branding`. Unknown top-level keys warn; unknown keys inside a section fail (typos) |
| Job spec | Unknown neutral keys are refused, so a typo such as `gpus:` can't silently change what runs |
| Fake adapter stub | Runs as a plain script (standard library only), not `python -m`, so each fake command starts fast |
| Crash-loop guard | Counts *failed starts in a row*: a start that ended non-zero, or never recorded an end (killed outright). An end by signal (preemption), a success, a guard, or a gap of more than 2 h between starts breaks the run, so a preempted job or a later resubmission under the same name isn't blocked. Kept in `<events dir>/<workload>/guard/attempts` |
| Time cap | 1.5 x `--expected-hours` per start, plus the hours in `guard/extend_hours`; TERM, 120 s grace, KILL; exits 0 so the job isn't restarted |
| Checkpoint pruning | `Checkpointer(keep=3)` removes only its own older checkpoint files in its own folder (by its name pattern); `keep=None` never removes any; `protect()` copies one out of pruning. Unreadable checkpoints are skipped, never deleted |
| In-job identity | `HPCNAV_*` variables first (set by `hpcnav submit` from Stage 2), then Slurm or PBS variables, then the host name with Run:ai's `-<n>-<m>` pod suffix removed (Kubernetes sets the host name to the pod name) |
| GPU samples in the job | Every 15 s, one `job.metrics` per minute with the averages (the plan's 60 s cadence) |
| Run:ai adapter, Stage 1 | Read-only: list, describe, logs, GPU samples. Job id = workload name (unique within a project), which also joins it with in-job events. Active workloads are described during `list_jobs` (restarts, stuck starts, GPU-hours); ended ones are read from the list only |
| Run:ai projects | A new optional `scheduler.projects` list in the site config (additive, so still `hpcnav.site/1`): the user's own projects, which `runai project list` shows |
| Run:ai GPU-hours | `gpu_ledger.py`'s code, verbatim: both "as a fraction" (`gpu_hours`) and "as whole GPUs" (`extra.gpu_hours_whole`) until spike S-6 says how fractions are charged |
| Run:ai restarts | Earlier pods that ended in `Error` or `Failed`; a running job with any reads "Restarting after a crash (attempt N)" |
| Run:ai list (after the Apollo checks, 2026-10-20) | `list --json --raw`, which carries `submittedBy` and times. Personal mode lists only the researcher's own workloads (`submittedBy` = the `whoami` email); `only_mine = False` shows the whole project, for site mode later |
| Run:ai end time and reason | From the last *end* event (`Completed`, `Succeeded`, `Failed`, `BackoffLimitExceeded`), not the last event: warnings arrive hours after the end |
| Run:ai waiting and restarting | A `Pending` job with earlier failed pods is restarting, not waiting. The waiting sentence quotes the scheduler only for scheduling events (`Unschedulable`, `FailedScheduling`, inferred until S-7), else "Waiting for a free GPU", or "Waiting to start" for a CPU job |
| In-job identity on Run:ai | `RUNAI_JOB_NAME` and `RUNAI_PROJECT` (seen in pods 2026-10-20) before the pod-name rule |
| Verdict names | `gpu-bound` -> working well; `host-bound` and `bursty` -> waiting on the CPU; `input-bound` -> waiting on data; `idle-held` -> idle; `unclear` with low use and memory headroom -> too big a GPU; a stuck start with a GPU -> held but not started. `unclear` otherwise, a restart loop or a non-finite loss streak give no efficiency verdict (the job state and guards report those) |
| Verdict timing | None in a job's first 10 minutes, over the last 20 minutes of samples, and only with at least 3 samples spanning 5 minutes |
| `verdict.feedback` | A new event kind in v1 (additive): `{verdict, detail, thresholds_version, agrees, note}` |
| Doctor hook signature | `doctor_checks(ctx)` receives the doctor context (site, adapter, pack, time left), not nothing as the plan's table said: a check needs the connection |
| Doctor ordering | Connection, scheduler version and a real access call come first; if one fails, the rest are skipped and the report says so, rather than repeating one cause |
| Draft sites in doctor | The trust label is reported, not warned about: a draft site would otherwise make every run exit 1. `stale` warns |
| Compat-library rule | Fail only for a `libcuda.so.<version>` actually present on `LD_LIBRARY_PATH` with an older driver branch than the host's; warn when newer (forward-compatibility mode); a listed but absent folder is fine. Changed after the first live run flagged NGC 25.06's absent `compat/lib` |
| Environment check | Runs inside the cluster (`python -m hpcnav_job.envcheck`, a free CPU job), because the environments live on the PVC or in images; doctor reports the latest result and warns after 30 days |
| Site command alias | The `hpcnav` entry point reads its own name: run through a link named after a site's `command_alias`, it adds `--site`. Making the link is WP1.9 |
| Read commands' data | Live job state from the adapter, everything from inside jobs from the store, through one query layer (`hpcnav.queries`) the API will share. A refresh step records state changes as events; `what-changed` shows transitions only, so the first look is a baseline |
| Jobs listed | Active first (stuck, restarting, running, starting, waiting, paused), then those that ended in the last 7 days; `--all` for everything. Suspended workspaces are always listed |
| GPU-hours for ended jobs | Always from `describe` (a list may lack start times), cached once a job has ended |
| Agent detection | `--agent`, `HPCNAV_AGENT`, then each app's variables: Claude `CLAUDE_CODE_ENTRYPOINT=claude-desktop` (observed), `CLAUDE_CODE_CHILD_SESSION=1` (docs; `CLAUDECODE` alone is also set in IDE terminals people type in); Codex `CODEX_THREAD_ID`, `CODEX_SESSION_ID`, `CODEX_CI` (source only); then `AI_AGENT` |
| Paste mode | `--for-chat` on jobs, status, logs and what-changed: emails, hosts, addresses, tokens and the job's users and nodes are removed; `--restricted` also hides file names and paths; at most 2,500 characters |
| Agent files | Generated in this repository by `hpcnav agent-files`, not by the onboarding guide's `build_claude_skills.sh` as the plan said: core reads the site pack directly. Moving it there, or the skill here, is a later pull request |
| Blocked commands | A site-pack file with a glob `pattern` (Claude) and token `prefixes` (Codex, which has no mid-pattern wildcard). Inferred entries are used too: blocking more is the safe direction |
| Allowed, asked, blocked | Allow the read commands; ask for every command that changes something, Stage 2's included already (`approve` always); deny the site's blocked commands. Settings make the safe path easy and are not a security boundary |
| Approvals (revised 2026-10-20, user) | **Every approval needs the system dialog** (fingerprint or password) that `hpcnav approve` shows, or the dashboard with a passkey. The agent app's prompt is an extra, never the approval: in S-9, Claude Desktop's Code tab (Ask permissions) and Codex in the ChatGPT app both ran `hpcnav approve` with no prompt, while deny and forbidden rules held; the Claude Code CLI asked in every mode. Supersedes "the app's prompt is the approval, a dialog above the higher limit" (2026-10-15) |
| Known errors | Site pack entries first, then three generic ones in core (CUDA out of memory, no space left, missing module). The `hpcnav.known_errors` plugin group is not read yet: the rule that plugins load only when a site names them needs a site-config key first |

## Decided before the build

| Topic | Decision | Date |
| --- | --- | --- |
| Name | HPC Navigator; package and command `hpcnav` (trademark search still to do) | 2026-10-14 |
| Site command alias | A site may rename the command (Apollo: `apollo doctor`) | 2026-10-14 |
| Agent integration | Command line first: `hpcnav` commands, a Claude skill and `AGENTS.md` for Codex from one site pack, recommended settings, paste mode for chat-only users | 2026-10-15 |
| Where the rules live | `hpcnav.actions`, shared by the command line, the dashboard and any later MCP wrapper | 2026-10-15 |
| Team leads | Project totals only; per-member detail only for members who opt in | 2026-10-14 |
| Server side | Python, FastAPI, server-sent events | 2026-10-14 |
| MCP | Later and optional, only on pilot demand or with site mode | 2026-10-15 |
| Modularity | Adapter interface with capability flags, connection layer, neutral job spec, entry-point plugins, several sites per user, built-in fake adapter | 2026-10-15 |
| Adding sites | One folder per site; four contribution levels; dialects per version; four versioned contracts; site kit; trust labels; source tags | 2026-10-15 |
| Store | SQLite in personal mode, PostgreSQL in site mode | 2026-10-14 |
| Front end | React + TypeScript + Vite; built files ship in the Python package | 2026-10-15 |
| Approvals | In the agent's chat; revised 2026-10-20: a system dialog for every approval (see above) | 2026-10-15, revised 2026-10-20 |
| Approval limits | More than 1 GPU or 8 GPU-hours needs approval; the higher limit (4 GPUs or 50 GPU-hours) adds no step since 2026-10-20 (open) | 2026-10-15 |
| Event retention | 90 days, HPC Navigator's own files only | 2026-10-14 |
| Data routes | Globus and generated sftp commands first; in-pod downloads; copyparty last resort or dropped | 2026-10-15 |
| Portability | Run:ai adapter in full; read-only Slurm adapter tested in Docker; others on demand; `none` adapter floor | 2026-10-20 |
| Licence | Apache-2.0 proposed, **pending** with SIH | — |

## Contract rules (§5B.3)

The event schema (`hpcnav.event/1`), site config (`hpcnav.site/1`), job spec
(`hpcnav.jobspec/1`) and adapter interface (`plugin_api = 1`) each carry a version. Within a
major version nothing a site relies on breaks: adding an optional field, an event kind or a
capability flag is fine. Renaming or removing something means marking it deprecated, warning for
two releases, and removing it only in the next major version. Readers keep and ignore unknown
event fields; ingest keeps events of kinds it doesn't know.

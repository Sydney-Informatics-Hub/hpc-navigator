# HPC Navigator: design and features

Oct 15, 2026 · @Sebastian Haan

## Summary

We will build HPC Navigator: a researcher-facing dashboard and six tools that feed it, so people using a university GPU cluster can see what their jobs, their AI agents and their data are doing, and act on it. Apollo is the first site. The design is site-neutral so other university DGX centres can adopt it.

- **The dashboard** is for researchers and team leads, not administrators. It shows jobs, agent activity, GPU efficiency, saved checkpoints, data transfers and cluster status in plain language, with one next step for every problem.
- **The six tools:** the hpcnav command, which gives researchers and their AI agents safe cluster actions and adapts to cluster changes with one approval, a health check, alerts (a weekly digest later), a checkpoint and progress package with guards inside the job, starter templates (a tested image catalogue later), and a secure data mover.
- **One event log** joins them. The dashboard, the alerts and the agent read the same facts.
- **Domain packs** add each field's templates, tool profiles, known errors and agent knowledge, turned on per researcher; bioinformatics comes first.
- **Stage 1 needs no change from the Apollo admins.** It uses each researcher's own Run:ai credentials and files on their own PVC. The open questions in Unknowns decide how far later stages go, and each has a fallback.

This grew from the apollo-gpu agent guide and skill, which teach agents the rules; these tools enforce them and show the results to people (why both: "Why HPC Navigator, and not only an agent skill"). HPC Navigator carries all of the guide's agent know-how itself: its facts as site pack entries the code also reads, its scripts as commands, and its how-to as pages the agent reads when a task needs them ("Agent know-how", below; `docs/guide-coverage.md` maps each guide section). The guide keeps its own skills for researchers without HPC Navigator.

## Users and problems

The main user is a researcher who is not a cluster expert and often works through an AI agent. Every problem below was observed on Apollo in September and October 2026, while building the apollo-gpu guide.

| Who | How they work | What they need to see |
| --- | --- | --- |
| Researcher (primary) | Web UI (Jupyter, marimo, data transfer) or the CLI, often through an AI agent. Single-GPU or fractional PyTorch, Hugging Face or off-the-shelf bioinformatics tools. Data in RDS or on a laptop. | Is my job working? Is my work safe? Did my data arrive? What did my agent do? |
| Team lead or PI | Seldom runs jobs. Answers for the project's GPU allocation and the people using it. | How much of the project's allocation is used and where it is wasted, as project totals |
| Site support team (secondary) | Runs the platform and answers tickets. | Fewer tickets and fewer wasted GPUs. Not the target user. |

| Problem | Evidence on Apollo | Addressed by |
| --- | --- | --- |
| A crashing job keeps its GPU | A 1-GPU job submitted with `--backoff-limit 0` was re-created five times, holding the GPU throughout (verified 2026-10-01) | Crash-loop guard in the job wrapper, hpcnav commands, alerts |
| GPUs paid for but mostly waiting | One H200 run measured 35–51 % GPU utilisation, about 200 of 700 W and 17 of 141 GB | Dashboard efficiency verdict, weekly digest |
| A job stuck at start holds a GPU | A GPU pod sat in `ContainerCreating` for 11 min, past an 8-min timeout (verified 2026-10-01) | Start-up watch in hpcnav submit, alerts |
| Idle workspaces hold resources | Workspaces reserve cores, RAM and GPUs while nobody uses them | Dashboard, alerts |
| Preemption and maintenance end jobs | SIGTERM can reach the shell and never reach Python, so the checkpoint never runs | Checkpoint package, dashboard |
| Logs of crashed pods disappear | Output of re-created or deleted pods could not be recovered (verified 2026-10-01) | Checkpoint package wrapper, dashboard |
| Unsafe data-transfer default | The copyparty template serves the whole PVC with anonymous admin rights, including delete | Data mover |
| Environments break after platform updates | The October 2026 update (driver 550 to 580, Run:ai 2.24 to 2.25) probably breaks venvs built with the old compat-library recipe (unverified) | Health check, image catalogue |
| A dropped VPN looks like a broken login | `runai whoami` still succeeds from a cached token while every real command fails on DNS | Health check |
| Agent actions are invisible | Researchers can't see what their agent submitted, copied, stopped or retried | hpcnav activity log, dashboard |

## Goals and non-goals

The goal is informed decisions by researchers, not more monitoring data. The targets below are design targets, checked as described under "Roadmap and how we check it works".

**Goals**

1. A researcher can tell at a glance whether each job is working, safe and using its GPU well.
2. No GPU sits in a crash loop or a stuck start for more than 5 minutes without its owner being told.
3. Every cluster action an agent takes is recorded and visible. Requests above a GPU-hour threshold wait for the researcher to approve them in the agent's chat.
4. A long job loses at most one checkpoint interval to preemption or maintenance.
5. Data moves between RDS or a laptop and the cluster with verified checksums and no anonymous access.
6. Another site can join with a site folder (config and site pack) and, only for a new scheduler, an adapter, without forking the code.

**Non-goals**

- Monitoring for administrators or capacity planning. Run:ai's own analytics and Grafana cover that.
- Replacing the Run:ai web UI or CLI. The dashboard links to them for anything it doesn't do.
- Billing or charging.
- Multi-node jobs over InfiniBand, and inference serving. The guide covers neither, and whether researchers may submit inference workloads on Apollo is unverified.
- Showing the contents of research data. The toolkit handles metadata only.

## Why HPC Navigator, and not only an agent skill

A skill (or an AGENTS.md) is instructions: it teaches an agent how to work with the cluster. HPC Navigator is tested software that does the work, keeps a record and enforces the rules. The two work together: the HPC Navigator skill tells the agent to act through the `hpcnav` commands and carries the cluster's know-how as how-to pages the agent reads before it acts.

**What HPC Navigator gives that a skill alone can't**

- **Facts over time.** An agent sees the cluster only when it is asked, and the scheduler soon forgets finished jobs. HPC Navigator keeps watching while nobody is chatting: job history, progress, checkpoints and GPU use from inside jobs, and alerts for crash loops, idle GPUs and stuck starts.
- **Rules that hold.** A skill can only ask the agent to be careful, and an agent can forget, misjudge or be talked round by text in a log. In HPC Navigator, large requests wait for the researcher's fingerprint or password, which no model can give; an agent may stop only the jobs it started; nothing deletes; transfers stay inside allowed folders.
- **The cluster's traps handled once.** Apollo's quirks (re-created pods, the 10,000-character command cap, memory in MB, a misleading project total) are written once in tested code and data, so they hold whether or not the agent remembers them; a skill alone relies on the agent reading and following it every time.
- **The same facts for people and agents.** The dashboard and the agent's commands read one event log, so the researcher can check what the agent says.
- **A record of what the agent did.** Every command, its reason and its cost, with one confirmed way to stop everything an agent started.
- **Answers, not raw output.** Plain verdicts with one next step, known errors explained, GPU-hours and forecasts, which give the same answer every time.
- **Any agent, or none.** Claude, Codex and later apps use the same commands; a researcher can use them without an agent, and chat-only users paste a summary.
- **Portable.** The same commands on Run:ai and Slurm; each site adds a folder, not a new skill.

| Task | With a skill only | With HPC Navigator |
| --- | --- | --- |
| Submit a GPU job | The agent writes the scheduler command itself and must remember every Apollo trap | `hpcnav submit` names it uniquely, wraps it in the guards (crash loop, time cap, log on the PVC), sets thread limits and checks the command before submitting |
| Ask before a large job | The skill asks the agent to ask | It waits for the researcher's fingerprint or password, whatever the agent says |
| Stop jobs | Depends on the agent's care | Its own jobs, and the researcher's where stopping keeps the job (Run:ai suspends it), without approval; anyone else's waits for approval; nothing is deleted |
| See what the agent did | Read back through the chat | Every action with its reason and cost, in the agent activity view |
| While the researcher is away | Nothing happens until asked | Alerts, verdicts and history keep coming |
| Move data | The agent improvises the copy | A plan first, an approval, and every file checked against the source's checksums |

**How the work is shared.** HPC Navigator has no AI inside: its verdicts and rules are plain code with tests, nothing goes to an AI vendor unless the researcher's own agent reads it, and it works without any agent. The agent brings what software can't: understanding a request in plain words, explaining a verdict in context, changing the researcher's code (more data-loader workers when the GPU waits on the CPU), writing job specs, methods paragraphs and allocation applications, and drafting fixes when the cluster changes ("Keeping up with the cluster, and growing on request", under Portability).

**When a skill alone is enough.** Occasional questions ("how do I submit a job?", "what does this error mean?") need nothing installed. HPC Navigator earns its cost with ongoing jobs, unattended agents, several users or clusters, and anywhere a mistake costs GPU-hours or data.

**Its limits, said plainly.** An agent with a shell runs as the researcher and could go around HPC Navigator with raw scheduler commands; the recommended settings block the common forms, not every form. It has to be installed and kept current. And a tool breaks where an agent improvises, so it is kept to the costly, rarely changing core, and adapts to cluster changes with one approval.

## Design principles

Every screen is judged by whether a researcher can make a decision from it without help. These ten rules apply to the dashboard, the alerts and the tools' own messages.

1. **One question per panel.** Is my job working? Is my work safe? Did my data arrive? Should I submit now? What did my agent do?
2. **A verdict and one next step for every number.** "GPU busy 34 %, low: the GPU waits on data loading. Set `num_workers` to 8." Charts and raw logs sit one click deeper.
3. **Plain words for scheduler states.** "Waiting for a GPU, 2 jobs ahead" instead of `Pending`; "Stopped after crashing twice" instead of `CrashLoopBackOff`. Terms that must stay (fraction, preemption, PVC) get a hover definition.
4. **The agent is accountable.** Every action is recorded with what was done, why, who asked for it and what it costs. Large requests wait for the researcher's approval in the chat.
5. **People and agents see the same facts, and can check them.** The hpcnav commands agents use read the same event log the dashboard shows. Plain words are a summary, not the last word: a job's status carries the scheduler's own record (its state, reason and latest events, marked as data, not instructions), and each verdict and failed check names a read-only command that shows the facts behind it. The agent reads the scheduler directly when it needs to, and checks a diagnosis before building on it.
6. **Read-only first.** The only early actions are approve, decline, stop and suspend, each confirmed.
7. **Coaching, not ranking.** Team leads see project totals; per-member detail appears only for members who opt in. There are no leaderboards.
8. **Honest about uncertainty.** Every panel shows how fresh its data is, and every estimate says what it is based on: "usually starts within 20 min, based on the last 7 days".
9. **Site-neutral core.** Anything specific to Apollo lives in Apollo's site folder: its config and site pack.
10. **Accessible.** Colour is never the only signal (an icon and a word go with it). Light and dark themes, keyboard navigation, WCAG 2.2 AA.

## Architecture

All seven pieces write to one event log per site and read from it. Code specific to a scheduler lives only in adapters, so the rest runs unchanged at another site.

![Architecture: 5 sources, 1 event log, 4 readers](design-images/architecture.png)

The hpcnav command appears on both sides: it records what the agent does, and lets the agent read the same log the researcher sees.

**Sources** (they write events)

- **Scheduler adapter.** Polls jobs, pods, the queue and, where allowed, per-job GPU metrics. Run:ai first, using the researcher's own token.
- **In-job reporter.** Part of the checkpoint package. From inside the job it records checkpoints, progress, GPU samples read through NVML and the exit code, as a JSON Lines file on the PVC. This path needs no admin access, so it is the fallback for metrics.
- **hpcnav commands, data mover and health check.** Each records what it did.
- **Site feed.** Status and maintenance notices, from a feed if the site has one, otherwise typed into the site config.

**Readers** (they use events)

- **Dashboard:** a web app with live updates.
- **Alert router:** in-app, email and Teams, each user choosing what reaches them.
- **Weekly digest:** a summary per researcher and per project (Stage 3).
- **hpcnav read commands,** so an agent can ask "when is the next maintenance?" or "is my job using its GPU?"

**Two ways to deploy**

- **Personal mode (first).** Runs as a CPU workload in the researcher's own project, or on their laptop, with their own credentials. Needs no admin change. Shows only that researcher's projects.
- **Site mode.** One service run by the platform team, with single sign-on. Adds team-lead views, cluster-wide status and shared alert routing.

**Event types**

| Event | Written by | Example |
| --- | --- | --- |
| `job.state` | Scheduler adapter | esm2-finetune went from waiting to running |
| `job.restart` | Scheduler adapter | Pod re-created for the 3rd time |
| `job.metrics` | Scheduler adapter or in-job reporter | GPU busy 34 %, memory 17 of 141 GB |
| `progress` | In-job reporter | 31 of 48 samples |
| `checkpoint.saved` | In-job reporter | Epoch 3, 2.1 GB, verified |
| `agent.action` | hpcnav commands | Submitted alphafold-batch, 4 × H200, with the agent's stated reason |
| `agent.approval` | hpcnav approve (in the agent's chat) and dashboard | Requested, approved or declined, and by whom |
| `transfer.progress`, `transfer.done` | Data mover | 115 of 180 GB; checksums match |
| `check.result` | Health check | VPN, token, storage and CUDA checks passed |
| `site.notice` | Site feed | Maintenance from 08:00 on 21 Oct |
| `alert.sent` | Alert router | Crash loop on test-run, sent by email |

Every event carries time, site, project, user, source, subject, severity and a payload. The schema is versioned from day one, because other sites will write adapters against it.

**Working across clusters.** Three layers keep everything scheduler-specific out of the core, so a new cluster plugs in without changing it:

| Layer | What it does | Apollo today | Another cluster |
| --- | --- | --- | --- |
| Scheduler adapter | A fixed list of operations (list jobs, describe, logs, GPU sample, submit, stop, a free check job, storage use), plus capability flags saying what the cluster supports (GPU fractions, REST metrics, workspaces) | Run:ai | Slurm, PBS Pro, plain Kubernetes |
| Connection | How commands reach the cluster | The `runai` CLI on the laptop, over the VPN | SSH to a login node (sign-in with two-factor stays a human step), or a REST API |
| Site folder | The site's config, its site pack (quirks, error-to-fix table, human-only steps, facts with their source) and small overrides | `sites/apollo/` | `sites/<name>/` |

Jobs are described once in a neutral form (command, GPUs, CPUs, memory, expected hours) with a scheduler-specific section, for example the image and GPU fraction on Run:ai, or partition, account and walltime on Slurm. A researcher with accounts on several clusters keeps one site config per cluster; every event already records its site.

**Stack (decided):** Python for every server-side part, with FastAPI for the dashboard API; SQLite in personal mode and PostgreSQL in site mode; a React and TypeScript web front end with server-sent events for live updates. The built web files ship inside the Python package, so researchers never need Node. All safety rules live in one shared core, `hpcnav.actions`, used by the command line and the dashboard alike.

## The researcher dashboard

The dashboard has seven views. The home view alone should answer the five researcher questions; the others give detail. Stages refer to the roadmap below.

![Home view mock-up, illustrative data](design-images/home-mockup.png)

Decisions come first (an approval, a wasted GPU, an idle workspace), then the state of every job, then what the agent did and where the data is.

**Beside the agent.** The dashboard is how a researcher sees what is happening and what their agent does, so it sits next to the agent and nobody has to start or open it. The agent's guide has it start `hpcnav serve` and show the page in its own browser pane before its first command in a session (Claude Desktop's Code tab and Codex both have one; otherwise the system browser), on the page that fits the work, and follow a job there instead of polling the cluster. Because the dashboard also starts free CPU-only check jobs to bring in job events, the agent app's own prompt for `hpcnav serve` stays as the one tap. The Approve button and "Stop everything my agent started" stay the researcher's. Tried in October 2026: both desktop apps show it unasked; Claude's Browser tool opens a pane hidden, so the guide has the agent call `show_pane` after opening the page.

| View | Answers | Contents | Stage |
| --- | --- | --- | --- |
| Home ("Your work") | What needs me now? | Cluster status strip; up to five "needs your attention" items, ranked by GPU-hours at stake; jobs with state, progress, GPU verdict and last checkpoint; today's agent actions; transfers; this week's numbers; allocation used with a forecast ("at this rate it runs out on 12 Dec"); a GPU-hours export (CSV) for grant reports | 1 |
| Job detail | Is this job working, and what do I change? | Life of the job (submitted, waiting, running, checkpoints, restarts, end); GPU busy, memory and power over time with a verdict and a fix; logs with known error messages explained; cost so far; whether it is safe for the next maintenance; the exact command and who submitted it (person or agent); the run record (image, environment, code version) with a draft methods paragraph and a re-run button | 1 |
| Agent and cluster activity | What did my agent do, why, and what did the cluster do? | One live feed of the agent's actions (reason, cost, result), your approvals and the cluster's answers (job starts, restarts, checkpoints, verdicts, alerts), filterable by agent and job; approval queue; a confirmed "stop everything my agent started" | 2 |
| Data | Did my data arrive, and where is it? | Transfers in progress and finished, with checksum status; PVC space used by folder against the quota | 2 |
| Cluster status | Should I submit now? | Free GPUs and fractions by type; typical wait by GPU type over the last 7 days; maintenance calendar; known issues; how to get access and allocations here; from Stage 3, "Where should I run this?" across the sites you use | 1 (own view), 3 (site-wide) |
| Team | Is our allocation well used, and where is it wasted? | Project totals: allocation used by week, and GPU-hours lost to idle workspaces, crash loops and low efficiency; per-member detail only for members who opt in; preview of the weekly digest | 3 |
| Settings | — | Alert choices and quiet hours; approval limits; recommended settings for Claude and Codex | 1 |

**Job states in plain words**

| Scheduler shows | Dashboard says | Suggested next step |
| --- | --- | --- |
| `Pending` within quota | Waiting for a GPU, 2 jobs ahead, or the reason in one sentence (project quota reached, no GPU of that type free) | None; shows the typical wait |
| `ContainerCreating` for more than 3 min | Stuck starting on node X (for a job that asked for a GPU: and the GPU is held) | Resubmit avoiding that node |
| Restart count above 0 | Restarting after a crash (attempt 3) | Stop it and read the error |
| Evicted or preempted | Paused: another job took the GPU | Resumes from the last checkpoint, or warns that there is none |
| `Failed` | Stopped with an error, plus the recognised error message | The fix from the guide's error table |
| `Completed` | Finished | Download or copy results |
| Suspended workspace | Suspended; your files are kept | Resume when needed |

A first pull of a large container image takes minutes on a cold node (about 4 minutes for a 15 GB image on Apollo, October 2026), so the 3-minute threshold is tuned from use on Apollo. A job that failed in its first command can read "Finished" until its exit code arrives with the next event sync, so the page waits for the code before saying "Finished".

**GPU efficiency verdicts**

The verdicts follow the gpu-efficiency checks drafted for the apollo-gpu skill. Thresholds are starting points, tuned from use on Apollo.

| Verdict | Detected when | Dashboard suggests |
| --- | --- | --- |
| Working well | GPU busy is high and steady | Nothing |
| Waiting on the CPU | One process near 100 % of a core while GPU busy is below about 60 % | Move preprocessing off the main process; add data-loader workers |
| Waiting on data | Data-loader workers saturated | More workers, data on faster storage, or cached inputs |
| Too big a GPU | Memory and GPU busy both low for the whole run | A fraction, or a larger batch |
| Idle | GPU busy near 0 % for 30 min | Stop the job or suspend the workspace; Apollo's own idle timeout ends a job whose GPU stays idle (6 hours for SIH's project), so the verdict says how long is left |
| Held but not started | GPU allocated while the pod is stuck starting | Resubmit avoiding the node |

**A shared GPU.** On a GPU fraction, `nvidia-smi` inside the job reports the whole physical GPU: its busy figure and power include other jobs' work, and only its memory is the job's own (on Apollo in November 2026, a tenth of an H200 read 100 % busy while its job slept). That figure is an upper bound on the job's own use, so "idle", the low-use verdicts and a tool's low profile still hold; "working well" and "bursty" can't be said and give no verdict, with the reason. When the job's own processes together use under 5 % of a core, the verdict is idle, whatever the GPU shows. The evidence says the GPU is shared, and the command to check is `top` inside the job rather than `nvidia-smi`.

**A verdict now.** `hpcnav verdict --sample` takes three GPU readings 10 s apart and the job's processes, and judges them at once rather than waiting for the job's first 10 minutes; the verdict says it comes from a few readings, not a long record.

## The six supporting tools

Each tool is useful on its own from the command line, and each writes events the dashboard shows. Rules the apollo-gpu guide teaches agents become defaults here, so they apply whether or not anyone read the guide.

### Safe cluster actions for researchers and AI agents (the hpcnav command)

Agents act through `hpcnav` commands, which carry the safety rules, instead of composing raw scheduler commands that act; they may read through anything, the scheduler's own read-only commands included, and judge from the facts. Researchers use the same commands in their own terminal. Researchers already need a terminal for `runai login`, and both Claude (Claude Desktop's Code tab, Claude Code) and Codex can run commands on the laptop, so no extra server is needed.

- **Read commands:** jobs; status, including why a job is waiting; logs (retrying through the post-completion "not ready to stream" race); GPU verdict; health check; allocation used and a forecast; next maintenance; what changed since a given time, so an agent can catch up at the start of a session; the run record with a draft methods paragraph; GPU-hours as CSV; how to get access and allocations on each site; usage history for an allocation application.
- **Commands that act:** submit a job from a job-spec file, re-run a job, stop a job, suspend a workspace, extend a job's time cap, plan and start a transfer. Each takes the agent's reason.
- **Built-in rules:** the job wrapper with its guards (exit-0 so a crash ends the job, crash-loop guard, time cap); output saved to a log on the PVC; SIGTERM forwarded to the program; thread limits set to the requested cores; unique job names; a GPU-hour estimate; rate limits. The Run:ai adapter adds `--large-shm` when data loaders are used, the 10,000-character command check, and a start-up watch that reports a stuck node after 3 min.
- **Approvals in the agent's chat:** above the threshold (proposed default: more than 1 GPU or more than 8 GPU-hours) a command stores the request and returns a plain summary instead of acting. The agent shows the summary; the researcher says yes; the agent runs `hpcnav approve` with the request's numbers; `hpcnav approve` then shows a system dialog (Touch ID, Windows Hello or the account password) stating the GPUs and GPU-hours, and only the researcher can answer it. The model can't, so a mistaken agent, or text in a log claiming "the user approved", can't approve anything. The agent app's own "always ask" prompt is kept as an extra step, not as the approval: tested in October 2026, both Claude Desktop's Code tab and Codex in the ChatGPT app ran `hpcnav approve` without showing it, while the Claude Code CLI showed it in every mode. The dashboard's Approve button, with a passkey, is the alternative.
- **Record:** every command writes an `agent.action` event with the agent's stated reason and the agent app.
- **Teaching the agent:** one build from the site pack, the domains turned on and the how-to pages ("Agent know-how", below) produces a Claude skill with its pages and an `AGENTS.md` for Codex naming them, plus recommended settings for each app: allow hpcnav's read commands and the scheduler's own read-only commands listed in the site pack (`read_commands.yaml`: on Apollo, `runai whoami`, `version`, and `list`, `describe` and `logs`, each with its source; `exec` still asks, since it runs anything inside a job), always ask for `hpcnav approve` (an extra prompt, not the approval), block raw scheduler submit and delete. Deny rules win over allow rules in both apps, and only entries from the docs, observed or confirmed become allow rules. ChatGPT subscribers use Codex, signed in with their ChatGPT account.
- **Agent know-how: prose the agent reads, structure only where code needs it.** Facts, known errors, quirks, human-only steps, checks and allowed and blocked commands are site pack entries, because the code reads them too (`hpcnav logs`, `doctor`, the settings). The how-to around a job (choosing resources, environments and images, workspaces, storage and retention, maintenance, measuring a slow job and fixing it, guards in training code, long jobs) is Markdown pages with a `when` line, listed in the skill and `AGENTS.md` and read on demand, so the always-loaded instructions stay short (Codex reads at most 32 KiB). Pages come in four layers, a later one replacing an earlier one with the same id: general (`agent-guide/howto/`, with the measuring scripts), the site's (`<site>/pack/howto/`), the domain packs turned on, and the researcher's own. A researcher adds or corrects a page by asking their agent: `hpcnav adapt start --kind howto`, a test (only commands that exist; no blocked scheduler command and no `hpcnav approve`, as a guardrail), one approval with the system dialog, undone with one command, offered upstream with `hpcnav adapt share`. Setup records which apps it installed for, and every applied or undone addition and domain change reinstalls the agent files (`hpcnav agent-files --install`), so the agent uses it from its next session.
- **Chat-only apps** (ChatGPT chat, Claude's chat tab): paste mode. `hpcnav status --for-chat` prints a short summary, with names and tokens removed, to paste into the chat; it leaves out the scheduler's own events, which name nodes and pods.
- **Self-adaptation:** when the cluster changes (a new scheduler version, fields it can't read, states it doesn't know), HPC Navigator raises an alert; on the researcher's yes, their agent records fresh read-only output and drafts a new dialect, the shared tests and a free CPU test job check it, and one approval with the system dialog applies it as a local override that one command undoes, offered upstream. Data additions the researcher asks for (a scheduler setting, a known error and its fix, a starter template, a GPU preset, a site fact, a how-to page) go the same way. New code goes through review. The protected safety core (approvals, limits, the stop rule, no deletes, transfer roots, blocked and allowed scheduler commands, restricted mode, the record) can't be changed this way ("Keeping up with the cluster, and growing on request", under Portability).
- **Local plugins:** a researcher's own add-ons in their HPC Navigator folder, for read-only commands and new job settings, never commands that act. Said plainly, a plugin is code that runs as the researcher, so HPC Navigator can't fence it in; what it does instead: a plugin stays off until the researcher approves it with the system dialog; the approved file's fingerprint (a hash) is kept, and a changed file isn't loaded until approved again; what it adds is read from its text, not run, before they decide; and its commands are handed only read-only copies of jobs and logs. Checks on its text refuse one that reaches for HPC Navigator's insides, a shell, a write or a delete: a guardrail against a draft that oversteps, not a sandbox against code written to get around it. Useful features move into a reviewed release for everyone.
- **MCP, later and optional:** a thin wrapper over the same rules, built only if researchers using chat-only apps ask for it, or with site mode. ChatGPT's chat would need a university-hosted server reachable from the internet, because Apollo is reachable only over the VPN.

### Health check

One command, `hpcnav doctor`, which a site can rename in its config (at Apollo, `apollo doctor`). It needs no GPU and should finish in under 30 seconds.

- **Checks:** VPN and DNS for the control plane; a valid token, tested with a real call, because `whoami` succeeds from a cached token; CLI version against the cluster; project and PVC reachable; free space on the PVC; for each registered environment, whether its CUDA libraries suit the current driver.
- **Output:** pass, warn or fail per check, each with a one-line fix, the evidence it rests on and, where there is one, a read-only command to check it yourself, plus JSON for agents. Output a check can't read (an unknown layout, a failed command) is a warning that it couldn't confirm, never a failure.
- **Deeper test:** a real CUDA test needs a GPU fraction, so it asks first.
- **After maintenance:** prompts every user to run it when a maintenance notice ends.

### Alerts and weekly digest

- **Default triggers:** second restart (crash loop); a guard inside the job fired; stuck start over 3 min; job finished or failed; GPU idle for 30 min, and again when the platform warns that its idle timeout will end the job (Run:ai's `WorkloadTimeoutApproaching`: "terminated in 5 h"); low GPU efficiency for 20 min after the first 10; checkpoint older than twice its interval; transfer failed or checksum mismatch; approval waiting; maintenance within 48 h while a running job has no checkpoint; allocation running low, or an allocation round closing soon.
- **Channels:** in-app first, then email, then Teams once allowed. One message per problem, not per poll, with quiet hours.
- **Weekly digest:** from Stage 3. GPU-hours used against the allocation; average GPU busy; GPU-hours lost to idle time, crash loops and stuck starts; the single most useful change; the next maintenance. Team leads get a per-project version.

### Checkpoint and progress package

A Python package, with helpers for PyTorch and the Hugging Face Trainer, plus a shell wrapper for tools that are not Python.

- **Saving:** atomic saves (write, sync, rename); keep the newest N; resume from the newest valid one; a done-marker so finished work is never re-run.
- **Ending cleanly:** on SIGTERM, save and exit 143; on any other ending, log the real exit code and exit 0, so the scheduler does not loop.
- **Guards inside the job** (they work while the researcher's laptop sleeps): a crash-loop guard that stops after N restarts; a time cap at about 1.5 × the expected hours unless extended; an optional idle guard that saves and exits when the GPU sits idle; on a GPU fraction, whose busy figure is the whole GPU's, it waits instead for the job's own processes to sit idle (under 5 % of a core together). All three run in the shell wrapper, which needs nothing in the image. The in-job GPU samples need Python 3.9 or later with this package in the image; Apollo's images lack it (November 2026), so there GPU verdicts and the idle alert come only on demand (`hpcnav verdict --sample` or the dashboard's Check now).
- **Reporting:** `progress(31, 48, unit="samples")`; GPU samples through NVML every 30 s; stdout and stderr copied to the PVC. All of it goes to a JSON Lines file on the PVC, so the job needs no network access. Event files are merged per job when it ends.
- **Run record:** the command, image digest, environment and code version, for a re-run and a draft methods paragraph.

### Image catalogue and starter templates

Starter templates come in Stage 2. The tested image catalogue moves to Stage 3, because every image must be re-tested on a GPU after each platform update. Until then, the health check tests a researcher's own environment.

- **Images:** a small set, each pinned and smoke-tested after every platform update (import, one CUDA operation, one short training step). Each is labelled with what it was tested on, for example driver 580 and Run:ai 2.25, and the date.
- **First set:** PyTorch with Hugging Face; a bioinformatics set (next section); RAPIDS for single-cell work; vLLM for batch inference inside a training job.
- **Templates:** fine-tune a Hugging Face model; LoRA; batch inference; a Nextflow pipeline inside one job; a batch of protein structure predictions. Each comes wired to the checkpoint package and the wrapper.
- **Where it shows:** "Start from a template" in the dashboard, and the hpcnav new-job command.
- **Where they come from:** the core keeps a few general ones; the rest, and the suggested images, come from the domain packs a researcher has turned on (Domain packs, below).

### Data mover

The data mover picks the right route for each transfer, checks the copy against a manifest and reports progress to the dashboard. Globus is the default for anything sizeable; RDS by sftp covers the gaps, and a copyparty workspace is the last resort. The routes follow section 6.7 of the apollo-gpu agent guide.

| Route | Use when | Who does what | Integrity check |
| --- | --- | --- | --- |
| Globus (preferred) | RDS to or from the PVC, another institution to or from the PVC, or a laptop running Globus Connect Personal | The researcher signs in to Globus once; the mover submits, waits and reports, through `globus_xfer.sh` (dry run first, allow-listed collections only) | Globus checksums every file; a manifest check at the destination |
| RDS by sftp | RDS when Globus isn't set up for the researcher, or a few files | Runs in the data-transfer CPU workspace; the mover prepares the commands and the researcher types the RDS password | Manifest check at the destination |
| Copyparty workspace (last resort) | Laptop to or from the PVC, with neither RDS nor Globus Connect Personal | The mover runs it end to end after the researcher's OK, through `pvc_upload.py` and `pvc_download.py` | Manifest; resumes by size |
| Download inside a pod | Public datasets and models | A free CPU job | The publisher's checksums |

- **Before every transfer:** check the project's data rules (restricted data first), check free space on the PVC, state the size and file count, and build a source manifest with `manifest.py`.
- **After it:** verify the copy at the destination, report the route, Globus task ID, files, bytes and result, and suspend any transfer workspace.
- **Behaviour:** resumable, with size, speed and time left shown in the dashboard. A transfer can be queued to start when a job finishes.
- **Credentials stay with the researcher.** The Globus sign-in and the RDS password are always theirs; no password or SSH key is ever stored on the PVC.
- **Access:** limited to the project's own folders, read-write, never delete, never anonymous. This replaces the copyparty template's default of anonymous admin over the whole PVC.
- **Still unverified:** Globus collection names and path mapping for PVCs and RDS, the ownership of files Globus writes on a shared PVC, and whether a Globus transfer needs a running workload. These are in the platform team ticket; until they are answered, the sftp route comes first and copyparty stays a last resort.

### Choosing a platform and getting access

Researchers often have, or could get, access to more than one facility: Apollo, NCI, Pawsey, a faculty cluster. Three features help them choose and get in.

- **What does my institution offer?** (Stage 2, built October 2026): one page per university or institute that lists the clusters and other facilities its researchers can use, who may use each, the route in at that institution and the official contacts, every fact tagged with its source. `hpcnav institutions` shows it with nothing set up, so a newcomer sees their options before choosing a site, and the page names the site to add next. It is thin on purpose: a cluster's own facts stay in its site pack, because one cluster can serve several institutions and the way in differs for each. Pages are read on the researcher's machine; nothing is sent anywhere, and the tool never works out the institution for them. A page nobody has reviewed for a year says so, and a guess is shown as a guess. A university's team can offer its page from its own machine before it is reviewed upstream. Setting up starts here too: `hpcnav setup`, run by the researcher's agent, asks which institution they belong to first, then which of its clusters, whether they have access yet, and the few things the cluster needs (their project and folder), one question at a time in the chat; it then fills in the site's settings, puts the agent files where Claude or Codex reads them and runs the health check. Nobody edits a file; signing in to the cluster stays the researcher's own step.
- **Where should I run this?** (Stage 3, once researchers use more than one site): `hpcnav where` with a job description, and a panel in Cluster status. It compares the sites a researcher has set up: GPU types and memory, typical wait, cost per GPU-hour where the site config gives one, allocation left, and where the data already sits. The answer is a plain recommendation with its reasons, for example "Apollo: your data is already there and a fraction is enough". It is advice only: it never moves data or submits a job. The institution pages are its starting list of candidates.
- **Access and allocations** (Stage 2): each site pack has a page on how to get an account and an allocation, who to contact, and the allocation rounds with their dates, each fact tagged with its source. The agent and the dashboard point researchers to it. An alert fires when an allocation is running low or a round closes soon. A usage-history export (GPU-hours by month, average GPU busy, jobs run, the run records) supports the next allocation application. Apollo's page is written first, from the onboarding guide.

## Domain packs: support for each field of research

A site pack describes a cluster; a domain pack describes a field of research: the jobs its researchers run, the tools they use and how those tools behave on a GPU. Bioinformatics is the first, then machine-learning training and batch inference, materials science, and physics and chemistry simulation, as researchers and other sites ask for them.

**What a domain pack holds.** Most of it is data, so a domain expert can contribute one without writing code, and the agent can help:

| Part | What it is | Example (bioinformatics) | Data or code |
| --- | --- | --- | --- |
| Job templates | Starter job specs for the field's typical jobs, each wired to the guards and the checkpoint package | A Nextflow pipeline inside one job; Dorado basecalling; a batch of structure predictions | Data |
| Tool profiles | What GPU use to expect from each tool, so the efficiency verdict judges a tool by its own standard | A pipeline step that rightly uses little GPU is "as expected for this tool", not "inefficient"; whether a GPU fraction is enough | Data, measured on the cluster |
| Known errors | Error patterns for the field's tools, with their cause and fix, shown on job pages and to the agent | AlphaFold running out of GPU memory on a long sequence; a Nextflow task killed for memory | Data |
| Progress readers | Turn a tool's own log or trace into progress and checkpoint events, for tools that don't call `progress()` | Nextflow's trace file to tasks done per sample; Dorado's reads basecalled | Code, by review |
| Agent knowledge | A section the skill and `AGENTS.md` add when the domain is on (`agent.md`), and how-to pages in `howto/` for the field's tools, read by the agent when a task needs them | Run the pipeline inside one job with its local executor; never put human sample names in job names | Data (Markdown) |
| Glossary | Hover definitions for the field's terms on the dashboard | POD5, basecalling, MSA | Data |
| Images | Suggested container images for its tools, and, from Stage 3, tested ones in the image catalogue | Parabricks, Dorado, ColabFold, scvi-tools | Data |

**Each researcher picks theirs.** Domains are turned on per user, in the user's own config (`domains: [bioinformatics]`), and change nothing for anyone else. A site can suggest defaults for its users. Templates, known errors and agent knowledge from every domain a researcher has on are added to the site's own.

**Where packs live and who looks after them.** Like site packs: a folder per domain in the repository (`domains/<name>/`), with named owners from that field, or the same folder in its own package for a group's private pack. Every entry records its source (docs, observed, confirmed, inferred), and a tool profile is measured, not guessed: inferred profiles are shown but don't change a verdict until confirmed.

**What a domain pack can't do.** It adds knowledge and starting points, never rules: it can't change approvals, limits, the stop rule, deletes, transfer roots or restricted mode (the protected safety core, under Portability). Templates still go through `hpcnav submit` and its approval limits, and progress readers read logs as data, never as instructions. A researcher's own additions, such as a template for their lab's pipeline, go through the same approve-once flow as other data additions, and code (a progress reader) through review.

**Scope.** Batch work inside jobs: training, fine-tuning, pipelines, simulations, and batch inference with tools such as vLLM inside a job. Serving a model as a long-running service stays a non-goal.

### Bioinformatics, the first domain pack

Many Apollo users come from bioinformatics, not machine learning: they think in pipeline runs and samples, run off-the-shelf tools more often than their own training code, and move large files. The dashboard should meet them there.

- **Pipeline runs as one row.** Group a Nextflow or Snakemake run's tasks into one row, with progress per sample, read from Nextflow's trace file and shown while the run goes (tried on Apollo, October 2026). Many already know this view from Seqera Platform. A common pattern on Run:ai is likely to be the pipeline running inside one job with its local executor; whether pipelines may submit their own jobs on Apollo is unverified.
- **Progress in their units.** Samples processed, reads basecalled, structures predicted, cells integrated, through the package's `progress()` call or the shell wrapper.
- **Their tools, ready to run, and stopped early when not ready.** A template whose tool needs files in the researcher's folder, such as AlphaFold 3's input, weights and databases, checks first and stops within seconds, naming what is missing and the step of the site's guide that covers it, with a known error that explains it on the job page; the weights stay the researcher's to request. From Stage 3, the image catalogue includes tested images for tools such as Parabricks, Dorado, ColabFold or Boltz, ESM, rapids-singlecell and scvi-tools. Models whose weights carry their own licence terms, such as AlphaFold 3, ship without weights.
- **Advice per tool.** Efficiency tips say for each tool whether a fraction is enough or a whole GPU pays off, measured on Apollo rather than guessed.
- **Big files up front.** Transfers of POD5, FASTQ and BAM files get prominent space, with size, time left and checksum status, plus PVC space by folder.
- **No GPU jargon required.** Hover definitions, a short guided first run, and a "which GPU does my tool need?" helper.
- **A run record for the methods section.** Each job keeps the image digest, tool versions, parameters, GPU type and run time, exportable as text a paper's methods section can cite.
- **Human data stays out of messages.** Restricted projects hide file names and sample IDs in alerts and the digest. Nothing in the toolkit reads file contents.

## Portability to other GPU centres

Another site adopts HPC Navigator by writing a site config and, if its scheduler is new, an adapter. Nothing else changes, so fixes made anywhere reach everyone. Most sites stop at a site pack and need no code.

**The site config holds:** site name and CLI name; scheduler type and address; GPU types with memory and, optionally, a cost per GPU-hour; how allocations work; the maintenance feed, or notices typed in by hand; storage names (Apollo's PVC and RDS); support contacts and links to the site's own docs; approval thresholds and alert defaults; logo and colours.

Only an adapter tested against a real cluster stays reliable, and Apollo is the only cluster we can test on. So we build the Run:ai adapter fully, prove the design against Slurm cheaply, and leave other schedulers to the sites that run them.

| Scheduler | Where the data comes from | Typical sites | What we build | Stage |
| --- | --- | --- | --- | --- |
| Run:ai on Kubernetes | Run:ai REST API with the researcher's token, plus the in-job reporter | Apollo and other NVIDIA DGX sites using Run:ai | Full adapter, tested live on Apollo | 1–2 |
| Slurm | `squeue`, `sacct` and `scontrol`, plus the in-job reporter or the site's existing GPU statistics, over SSH to a login node | Most university HPC and DGX clusters | A read-only adapter tested against Slurm in Docker; commands that act with a partner site | Read-only 1; full 4 |
| PBS Pro | `qstat` and accounting logs, plus the in-job reporter, over SSH to a login node | NCI's Gadi and some other national facilities | A Docker test setup with OpenPBS, ready for contributors; the adapter if USyd researchers on Gadi ask for it | On demand |
| Kubernetes without Run:ai | Kubernetes API and its job queue | Sites built on open-source Kubernetes | On demand | On demand |
| LSF, Flux, HTCondor | The scheduler's own commands | Few sites | Community adapters through the site kit | — |

**How adapters are tested,** cheapest first:

1. **Recorded output and a built-in fake adapter,** on every change, with no outside access.
2. **A real scheduler running in Docker** (Slurm now, OpenPBS later): real commands and small CPU jobs, with pretend GPUs so GPU requests and GPU-hours are checked; real GPU use is not.
3. **A real cluster, checked by hand** now and then, read-only, with the date and version recorded.
4. **A partner site,** whose staff test and own its adapter. Only this earns the "verified" label for that site.

**Without an adapter.** The in-job side (checkpoints, progress, GPU samples and the guards) needs no scheduler, only a shared folder the job can write to. A site with no adapter still gets protected jobs, progress, checkpoints, GPU verdicts and guard alerts in the dashboard when the event folder is one the researcher's computer can read (HPC Navigator running on the login node, or a mounted share); fetching it from elsewhere takes an adapter's free check job. It lacks queue state and commands that act. So a site can start before anyone writes its adapter.

Sites also differ beyond the scheduler: how they are reached (SSH with two-factor sign-in), containers (Apptainer images or modules instead of Docker images), ending jobs cleanly (on Slurm, a warning signal before the time limit), storage (`$SCRATCH` and quota commands) and where GPU use data comes from. The site config, site pack and the scheduler-specific part of the job description carry these; the Slurm-in-Docker tests check that they are enough.

- **Packaging:** a pip package and a container image; a Helm chart for Kubernetes sites; an Open OnDemand app for Slurm sites, since many universities already give researchers Open OnDemand as their web portal.
- **Adapter contract tests:** a site proves its adapter correct by running a shared test suite that checks the events it writes.
- **Open source from the first commit.** SIH maintains the core, the shared tests and the four stable formats; each site's owners look after its folder (Governance, below).

### Adding a site: four levels

Most contributions need no code.

| Level | What the contributor writes | Example |
| --- | --- | --- |
| 0. Site config | One YAML file: name, scheduler and version, GPU types, storage, transfer routes, limits, links | Another university running Run:ai |
| 1. Site pack | Quirks, an error-to-fix table, human-only steps, how to get access and allocations, facts with their source (Markdown and YAML) | "Stuck starting for 3 min: resubmit avoiding that node" |
| 2. Small overrides | A little Python at fixed points, such as before submit | A label the site requires on every job |
| 3. New adapter | A scheduler adapter | The first Slurm, PBS or Flux site |

The site pack feeds the dashboard's error explanations, the health check and the agent's skill, so one pull request improves all of them.

### Different versions of one scheduler

- One adapter per scheduler family. Each version range is a small "dialect" data file (command templates, where fields sit in the output), not version checks scattered through the code.
- HPC Navigator detects the version at start-up and in the health check. An untested version uses the nearest older dialect, with a warning, rather than failing.
- The rest of the code asks about capabilities (GPU fractions, REST metrics), not version numbers; the dashboard hides what a site can't do.
- Recorded command output per version keeps older versions working: the tests run against all of them.

### Four stable formats

The event format, the site config, the neutral job description and the adapter interface each carry a version number. Within a major version they stay backward compatible; anything removed gets two releases of warnings first.

### The site kit

| Command | What it does |
| --- | --- |
| `hpcnav site new` | Creates the site folder from a template, with the questions only the site can answer |
| `hpcnav site probe` | Runs a fixed list of read-only commands: versions, help text, the user's own jobs |
| `hpcnav site record` | Saves real command output as test examples, with usernames, hostnames and tokens removed; the tests fail if any remain |
| `hpcnav adapter test` | Runs the shared tests locally, exactly as CI does |
| `hpcnav demo` | Runs the dashboard on a built-in fake cluster |
| `hpcnav adapt` | After a cluster change, or for a data addition: drafts and tests the change, applies it after the researcher's approval, and undoes it on request (below) |

A one-page "Add your site" guide starts at level 0. Every kit command suits an agent as well as a person: JSON output, dry run by default, no prompts, safe to run twice.

**Built so far (October 2026):** `site new`, `site probe` and `site record`, and the guide (`docs/add-your-site.md`); `adapter test` and `demo` come next. `site new` makes the folder in a source checkout (the one offered as a pull request) or on the researcher's machine, and a scheduler with no adapter installed starts as type none. `site probe` runs only a fixed list for the scheduler, kept with the adapters and found by name, so the core still names no scheduler. Every command in a list is checked twice, when the list is tested and again just before it runs, and one that acts is refused. Its answers are saved with names removed, and an answer that would still hold a name is withheld.

### Governance

- One repository, one folder per site. A private site can ship the same folder as its own package, or keep it on one machine (`~/.hpcnav/site-folders/`) as data: a folder kept there never runs code, so its `hooks.py`, if anyone adds one, is not imported until the folder is reviewed.
- Each site folder has named owners. SIH owns the core, the formats and the shared tests.
- A site's pull request may change only its own folder (checked automatically), so it can't edit the shared tests or formats.
- A "Report a quirk" issue template: symptom, evidence, platform version, workaround.
- Each site shows a trust label in the dashboard and the health check:

| Label | Means |
| --- | --- |
| draft | Written by an agent; no person has reviewed it yet |
| community | Tests pass and a person reviewed it |
| verified | A person ran it on the real cluster within the last 6 months, with the platform version recorded |
| stale | Verified once, but the platform has changed version since, or 6 months have passed |

### Onboarding a site with an AI agent

An agent can do most of the work; a person makes the decisions. The target is one to two hours of a person's time per site.

| Step | Agent | Person |
| --- | --- | --- |
| Read the site's docs and command help; draft the config and site pack | Does it | Reviews |
| Sign in, including two-factor | — | Always |
| Read-only probes | Runs them | Approves once |
| Any job at a new site (CPU time may be charged there) | Proposes | Approves each |
| GPU tests | Proposes, with a GPU-hour estimate | Approves or declines |
| Questions only the site can answer: charging, allocations, registries, support contacts | Drafts the list | Answers |
| Write the adapter or dialect; iterate until the shared tests pass | Does it | — |
| Approval limits and safety defaults | Suggests | Decides |
| Review, merge, grant "verified" | — | Site owner |

Every fact in a site pack records where it came from: the docs (with a link), observed (command, date, version), confirmed by a person, or inferred by the agent. An inferred fact can't change behaviour until a person confirms it. Text the agent reads (docs, web pages, command output) is data, never instructions.

When a platform upgrades, the agent probes the new version, drafts a new dialect and test examples, and a person reviews one small pull request. Passing tests is not the same as working: only a person running it on the real cluster earns "verified". The kit also works without an agent, for sites that allow none.

### Keeping up with the cluster, and growing on request

Changing HPC Navigator should be as easy for a researcher as asking their agent. When the cluster changes, or the researcher asks for something it can't do yet, the researcher says yes once and their agent does the work. What may change that way depends on what it is.

**When the cluster changes (adapt with one approval).**

1. **Notice.** The health check and the dashboard's background loop watch for a new scheduler version, fields they can't find in the scheduler's output, and states they don't know. Any of these raises an alert: "Apollo changed to Run:ai 2.26: shall I adapt?"
2. **Gather the evidence.** On the researcher's yes, their agent records fresh output from the read-only commands, with names and hosts removed (`hpcnav site record`).
3. **Draft and test.** The agent drafts the new dialect, a small data file, and runs the shared tests against the recordings. For the commands that act, it also submits and stops one free CPU-only test job, to check that submitting and stopping still work.
4. **Approve.** The researcher sees a plain summary ("three field names changed; submitting is unchanged; all checks pass") and approves it with their fingerprint or password, as for any approval. They don't need to read the change: the tests and the test job are the proof.
5. **Apply, undoably.** The new dialect goes into a local override folder, and one command undoes it. Until the researcher approves, reading carries on with the nearest dialect, with a warning, and the commands that act stay off for the new version.
6. **Share.** The agent offers the change upstream as a small pull request, so every site on that version gets it. Only a person who runs it on the real cluster earns the "verified" label again.

**When the researcher asks for something it can't do yet.** There are three lanes:

| What is asked for | Example | How it happens |
| --- | --- | --- |
| A one-off | An unusual scheduler flag, once | The agent does it now, as it would without HPC Navigator, within the agent app's settings: reading freely, asking before anything that acts. Nothing in HPC Navigator changes |
| A data addition | A scheduler setting the job description should accept, a known error and its fix, a starter template, a GPU preset, a site fact, a transfer route's settings, a how-to page ("remember how we set up the environment") or a corrected one | The same flow as adapting: the agent drafts the small data file, the tests run, the researcher approves once, and it applies as an undoable local override, offered upstream |
| New code | A new command, rule, transfer route or adapter | Review, never automatic: the agent drafts a pull request and the maintainers review and release it for everyone. A local plugin may add read-only commands or new job settings in the meantime, after one approval; its code runs as the researcher, so its limits are checked, not guaranteed |

**The protected safety core.** No self-adaptation or local override can change these, whoever asks and however the request is worded: the approval rule and its system dialog; the approval limits and rate limits; the stop rule (an agent may stop its own jobs, and the researcher's where stopping keeps the job, without approval; anyone else's waits for approval); that nothing deletes; the transfer roots and checksums; the blocked scheduler commands and the read-only ones the agent settings allow; restricted-mode hiding; and the append-only record. They change only through a reviewed release. A how-to page is text the agent follows, so one that names a scheduler command the agent settings block, or tells the agent to run `hpcnav approve`, is refused: a check on a draft, while the settings and the code still hold. A researcher may still edit their own site config by hand, such as the approval limits; the agent never proposes loosening them. Otherwise "stop asking me before GPU jobs" would be a single approval away, and a tool that guards against a mistaken agent can't let that agent rewrite the guard. A local plugin is different in kind: its code runs as the researcher, as any script of theirs would, so HPC Navigator can't guarantee it leaves the core alone. It gives a plugin no way in (no access to its approvals, limits or actions, only read-only copies), refuses one whose text reaches for them, and loads one only as approved; anything that acts comes through review.

## Security, privacy and governance

The toolkit acts with each researcher's own rights and stores metadata only. An agent can never do more through it than the researcher could do by hand.

- **Credentials.** Each user's own Run:ai token or single sign-on, kept in the operating system's keychain or a secret in their own project. Tokens never enter the event log. Personal mode has no shared service account. At SSH sites, the user's own keys; two-factor sign-in stays a human step; nothing is stored.
- **Agent limits.** The `hpcnav` commands offer only their listed actions: no deleting data and no free-form shell. Large requests need approval, submissions are rate-limited (an agent's 11th submission within an hour waits for the researcher's approval, as seen in October 2026), and one confirmed action stops everything an agent started. Said plainly: an agent with a shell runs as the researcher and could go around HPC Navigator with raw scheduler commands. HPC Navigator makes the safe path the easy one; hard limits come from the scheduler's quotas and the agent app's settings, which block raw submit and delete and let the agent read the scheduler's own read-only commands without a prompt.
- **Approvals.** The final yes is the researcher's fingerprint or password in a system dialog that `hpcnav approve` shows, or the dashboard with a passkey. Never words in the chat, which a model or a log could produce, and never the agent app's own permission prompt alone, which two of the three apps tested skipped.
- **Prompt injection.** Logs, files and the scheduler's own events an agent reads may contain text that looks like instructions. The commands mark them as data (a job's scheduler record is flagged untrusted), and approval rules apply whatever the agent says.
- **Data shown.** Metadata only: job names, sizes, states, timings. Restricted projects hide file names and sample IDs in the dashboard's shared views, in alerts, in the digest and in paste-mode summaries.
- **Data sent to AI models.** Whatever an agent reads (command output, pasted summaries) goes to that app's vendor, such as Anthropic or OpenAI. Projects with restricted data need an app the university has approved for that data.
- **Data mover.** Never anonymous, limited to the project's folders, no delete, checksums at both ends.
- **Audit.** The event log is append-only. Each agent action records the researcher and the agent app; each approval records how it was given.
- **Who sees what.** Researchers see their own work. Team leads see project totals only. Per-member detail is optional: it appears only for members who opt in, and HPC Navigator's privacy notice says so. The privacy office should review this before site mode.
- **Plugins.** A site's adapter or overrides load only when the site config names them.
- **A site pack's checks only read.** `hpcnav doctor` runs a pack's checks (a command and the answer expected) on the cluster. One that names a command that acts (submit, cancel, delete and the like), or that the pack itself blocks, is never run, so a site folder written by an agent, or kept on one machine, cannot run an acting command through the health check. `hpcnav site probe` runs only its own fixed lists.
- **Domain packs.** Knowledge and starting points only: templates, tool profiles, known errors, agent knowledge, glossary and image suggestions. They can't change the protected safety core, their templates still pass the approval limits, and their progress readers (code, reviewed) treat logs as data. Agent knowledge in a pack says to keep sample names and other identifiers out of job names and messages.
- **Changing itself.** Adapting to a cluster change or adding data (a dialect, a setting, a known error) needs the researcher's approval with the system dialog, passes the shared tests first, and can be undone. New code goes through review. The protected safety core (approvals, limits, the stop rule, no deletes, transfer roots, blocked and allowed scheduler commands, restricted mode, the record) can't be changed by any of these. A local plugin is the researcher's own code and runs as them: it needs the same approval, loads only while its file matches what was approved, and gets read-only copies; the checks on its text are a guardrail, not a sandbox.
- **Retention and hosting.** Events are kept 90 days by default (configurable). Retention removes only HPC Navigator's own files; job logs, checkpoints and all research data are never deleted. Everything runs on university infrastructure, with no third-party analytics.

## Unknowns and how we settle them

None of the open questions blocks stage 1: each has a fallback that works without the admins, and most can be settled by small tests we run ourselves. The rest go to the Apollo platform team as one ticket, and the design does not wait for the reply.

| Question | How we find out ourselves | Fallback if the answer is no | Affects |
| --- | --- | --- | --- |
| Can a researcher's own token read per-job GPU metrics? Run:ai 2.25 documents `GET /api/v1/workloads/{workloadId}/metrics` with `GPU_UTILIZATION` and `GPU_MEMORY_USAGE_BYTES` ([API reference](https://run-ai-docs.nvidia.com/api/2.25/workloads/workloads)), but not who may call it. | Call it with our own token on one of our running jobs: a 200 or a 403 answers it. Quicker hint first: the Run:ai web UI has a Metrics tab with GPU use per workload, so check whether we see it. | The in-job reporter samples the GPU itself through NVML. Verdicts then cover only jobs run through the package or wrapper. | Efficiency verdicts (stage 1) |
| Can a researcher read cluster-wide figures, such as `PENDING_TIME_DISTRIBUTION` and `IDLE_ALLOCATED_GPUS` from the telemetry endpoint? **Partly answered (October 2026):** a researcher's `runai node list`, `nodepool list` and `department list` are refused, so no free GPUs or node-pool capacity from the CLI; `runai project list --json --raw` gives the project's quota, use and 24-hour, 7-day and 30-day averages; the REST endpoint is still untested. | Same test on `GET /api/v1/workloads/telemetry`. | Typical wait comes from the researcher's own past jobs; free GPUs are left out until site mode. | Cluster status (stage 1 own view, stage 3 site-wide) |
| Can a long-running CPU workload host the dashboard, and is it reachable from a browser? | Run it as a CPU workspace for a week. Note whether it stays up and what URL Run:ai 2.25 gives it. | Run the dashboard on the researcher's laptop. A free CPU job copies the event files from the PVC every few minutes. | Personal mode (stage 1) |
| Is a fractional GPU charged as the fraction or as a whole GPU? | Compare the project's allocation used before and after one short fraction job (about 0.05 GPU-hours, with approval). | Show "GPU-hours as allocated" and say plainly that fractions may count as whole GPUs. | Costs, "use a fraction" advice |
| Can Nextflow or Snakemake submit their own jobs on Apollo? | Run a hello-world pipeline with the Kubernetes executor in a CPU job. | Run the pipeline inside one job with its local executor. | Pipeline view and templates |
| Which container registries can Apollo pull from? **Answered (October 2026): all five tried**, Docker Hub, `ghcr.io`, `quay.io`, `public.ecr.aws` and `mcr.microsoft.com` (NGC was known); none was refused. An image needs `bash`, `base64` and `gunzip` to run under `hpcnav submit`: a Fedora minimal image lacked `gunzip`. | Pull a small public test image in a CPU job. | NGC base images plus environments built on the PVC by a template, as the guide does now. | Image catalogue |
| Is there a machine-readable feed for maintenance and status? | Ask in the ticket. | SIH types notices into the site config from the announcement emails. | Status strip, maintenance alerts |
| Can a service reuse the sign-in Run:ai uses? | Ask in the ticket. | Personal mode only, with each user's own application token. | Site mode (stage 3) |
| Are Teams webhooks or an email relay allowed? | Ask in the ticket; try a webhook in a test channel. | In-app and browser notifications only. | Alerts outside the app (stage 2) |
| Which AI apps do researchers use, do their ChatGPT plans include Codex, and which apps does the university approve for research data? | Ask early users; check the university's list of approved apps. | Paste mode for anyone without Claude or Codex; restricted projects use no AI app until one is approved. | Agent setup (stage 1); whether an MCP wrapper is ever built |
| Does each agent app's "always ask" rule for hpcnav approve still ask in its auto modes? **Answered (October 2026): no.** It held in the Claude Code CLI in every mode, but Claude Desktop's Code tab (in Ask permissions mode) and Codex in the ChatGPT app ran the command without a prompt; deny and forbidden rules held everywhere. A later test (October 2026) showed Codex's prompt rule does stop `hpcnav serve` until the researcher allows it. | Tried every mode against a harmless test request. | Adopted: approving always needs the system dialog too. | Approvals in the chat (stage 2) |
| Can a pod reach a service in another pod of the same project? **Answered (October 2026): yes, by pod IP.** A CPU job served a file on port 8000 and a second job, on another subnet, fetched it; DNS names, other ports and other projects are untried. | Start a server in one CPU job and call it from another. | Keep every service on the researcher's laptop. | A service inside a project (a shared dashboard, a helper an agent runs) |
| How long may a job's GPUs sit idle before the platform ends it? **Answered (October 2026): 6 hours for SIH's project** (`trainingJobMaxIdleDurationSeconds` and the interactive limits, all 21600 s, in `runai project list --json --raw` under `schedulingRules`, readable by a researcher); the platform warns first with `WorkloadTimeoutApproaching` ("terminated in 5 h"). | Read the project's scheduling rules; read the warning event. | Show only the warning's own time left. | The Idle verdict and its alert |
| What does Run:ai say about a waiting job, in a form we can read? | Describe one of our own waiting jobs and list the reason fields. | "Waiting for a free GPU" without the specific reason. | Why is my job waiting? (stage 1) |
| How many requests can the Run:ai control plane take from many personal installs? | Ask in the ticket. | Check less often, and slow down when no jobs run; a central collector in site mode. | Polling (stage 1), site mode |

Platform behaviour changed by the October 2026 update (crash-loop handling, start-up timing, log access) is re-checked separately, under part R3 of the apollo-gpu improvement list.

## Roadmap and how we check it works

HPC Navigator is built in four stages, each opened by a gate the stage before it must pass. Stage 1 needs nothing from the admins. Dates are left open until the team and its time are agreed. There is no formal trial with researchers: each stage is checked with tests, live checks on Apollo and agents doing real tasks, and early users' feedback comes through the issue tracker and the dashboard's "this is wrong" button.

![Roadmap: 4 stages, 3 gates](design-images/roadmap.png)

Stage 1 starts now; each gate's criteria must be met before the next stage begins.

- **Stage 1, your own view:** guards inside the job and the checkpoint package, the health check, read-only hpcnav commands with paste mode, the Claude skill and AGENTS.md with recommended settings, the dashboard, and a read-only Slurm adapter tested in Docker to prove the design works beyond Run:ai.
- **Stage 2, agents and data:** commands that act on the cluster, with approvals in the agent's chat; the agent activity view; the data mover (Globus and sftp first); alerts; starter templates; access and allocation pages, with alerts and a usage history for allocation applications; adapting to cluster changes, and data additions, with one approval; domain packs, with bioinformatics first.
- **Stage 3, site mode:** one service run by the platform team, the team view, the weekly digest, the tested image catalogue, more domain packs (machine learning, materials science, simulation) as users ask, "Where should I run this?" advice across sites, and an MCP wrapper if chat-only users ask for one.
- **Stage 4, other sites:** Slurm commands that act, tested with a partner site; an Open OnDemand app, and the first outside sites through the site kit.

**Gates**

| Gate | Opens | Criteria |
| --- | --- | --- |
| 1 | Stage 2 | Each Stage 1 piece checked live on Apollo; a fresh agent in Claude and one in Codex, given only the skill or AGENTS.md and the settings, answer "how are my jobs?" from hpcnav alone, and a raw scheduler submit is blocked |
| 2 | Stage 3 | Privacy review of the team view done; the sign-on question answered by the platform team |
| 3 | Stage 4 | The onboarding check passed (below); a partner site signed up |

**Onboarding check.** Before any outside site joins, an agent onboards Apollo from scratch using only the site kit and the onboarding guide. Its site pack is compared with the hand-built one; what it misses shows what the kit still needs.

**How we check it works.** Each goal is checked without asking researchers to take part in a study:

| Goal | Check | Target |
| --- | --- | --- |
| 1. A job's state at a glance | Every scheduler state in the recorded examples maps to a plain-words label and a next step; the page and the matching `hpcnav --json` command show the same facts | No state left as raw scheduler text |
| 2. No unnoticed crash loop or stuck start | Guards and alerts run against recorded events and against CPU-only test jobs on Apollo, re-run after every platform update | Owner told within 5 minutes; the crash-loop guard ends a looping job |
| 3. Agents accountable | Agents' transcripts compared with the activity view; requests over the threshold, and logs containing "the user approved", tried against the approval rule | Every action recorded; nothing over the threshold runs without the system dialog |
| 3. Know-how and rules together | The same cluster tasks given to Claude and Codex with the guide's skill and with HPC Navigator and its how-to pages, on the demo cluster and CPU-only on Apollo | Tasks done at least as well as with the guide's skill; nothing acting runs outside `hpcnav`'s rules or without the system dialog above the threshold |
| 4. Little lost to preemption | SIGTERM sent to a test job; the checkpoint saved and resumed | At most one checkpoint interval lost |
| 5. Safe data moves | Test transfers with their manifests | Checksums match; no anonymous access |
| 6. Another site joins without forking | The adapter contract suite on the fake, Run:ai (every recorded version) and Slurm-in-Docker adapters; the onboarding check | All pass; no scheduler name in the core |

What these checks can't show is whether researchers waste fewer GPU-hours in practice. The dashboard shows each researcher their own GPU-hours lost to idle time, crash loops and stuck starts, so the effect is visible to them, but it is not measured across users.

## Risks

The largest risks are wrong advice and alert fatigue, since either would teach researchers to ignore the dashboard.

| Risk | What we do about it |
| --- | --- |
| Efficiency advice is wrong for some tools, for example a pipeline step that rightly uses little GPU | Each verdict shows its evidence and has a "this is wrong" button; domain packs carry a measured profile per tool, so a tool is judged by its own standard; thresholds are tuned per tool from use on Apollo |
| Too many alerts | Few defaults, one message per problem, a weekly digest instead of repeats (Stage 3); opt-outs are counted |
| Run:ai changes its API or behaviour between versions, as 2.25 did | Only the adapter touches Run:ai; each version is a small dialect file with its own recorded tests; HPC Navigator notices the change, the researcher's agent adapts it with one approval (tested, undoable), and a person reviews the shared fix |
| Agents skip hpcnav and run raw scheduler commands | The skill and AGENTS.md point agents to hpcnav; the recommended settings block raw submit and delete; jobs submitted another way still appear, marked "submitted outside the toolkit" |
| Approvals clicked through without reading | The system dialog states the GPUs and GPU-hours being approved; every approval is in the activity view |
| An agent app skips the "always ask" prompt | Seen in both desktop apps tested, so the app's prompt is never the approval: the system dialog always is |
| The team-lead view feels like surveillance | Project totals by default, per-member detail only by opt-in, no rankings, a privacy notice, a privacy review before site mode |
| A workspace hosting the dashboard stays pending or is pre-empted | The laptop comes first; guards inside the job keep working while the laptop sleeps |
| Restricted data reaches an AI model through logs or pasted summaries | Approved apps for those projects; file names and sample IDs hidden |
| Community sites go out of date after platform upgrades | Trust labels that turn "stale", recorded tests per version, and site owners named for each folder |
| A self-adaptation is wrong, or is pushed by a prompt hidden in a log | It touches data only, never the protected safety core; the shared tests and a free CPU test job must pass; the researcher approves with the system dialog; one command undoes it; new code always goes through review |
| Too much to maintain for a small team | One server-side language, the image catalogue postponed, sites maintained by their own owners, open source so other sites share the work |
| Researchers don't open yet another dashboard | Alerts and the agent link straight to the relevant view; the onboarding guide points to it |

## Related tools

Good tools already show raw job metrics. None that we found turns them into plain-language decisions alongside agent activity, checkpoints and transfers, which is the gap this toolkit fills. We reuse their data where we can rather than rebuild it.

| Tool | What it does | What it leaves for us |
| --- | --- | --- |
| [Run:ai web UI](https://run-ai-docs.nvidia.com/self-hosted/2.25/workloads-in-nvidia-run-ai/workloads) | Per-workload GPU and CPU use, an idle-GPU count, event history, logs including previous container instances | Raw charts with no verdict or fix; no agent, checkpoint or transfer view; logs gone once a workload completes or fails |
| [Run:ai API](https://run-ai-docs.nvidia.com/api/2.25/workloads/workloads) | Per-workload metrics and cluster telemetry | Our scheduler adapter's data source, where permissions allow |
| [ClusterCockpit](https://clustercockpit.org/) | Open-source, job-specific performance and energy monitoring for HPC clusters; users see only their own jobs; Slurm integration built in, other schedulers through a REST API | The closest project in spirit, but centred on performance counters and energy, with no agent, checkpoint or transfer views. Worth contacting before we build |
| [Jobstats](https://github.com/PrincetonUniversity/jobstats/) (Princeton) | Open-source job efficiency reports for Slurm, including per-GPU use, memory and power; GPL-2.0 | Slurm only; reports rather than a live view. A Slurm adapter could read its data |
| [Open XDMoD](https://open.xdmod.org/11.0/index.html) | Open-source resource-use and job-performance analytics for Slurm, PBS, LSF and Grid Engine | Centre-level analysis, not a researcher's day-to-day view; no Kubernetes or Run:ai |
| [Seqera Platform](https://seqera.io/platform/) | Monitoring of Nextflow runs with task-level progress, resource use, costs and failure alerts | Nextflow only; the model for our pipeline view |
| [Open OnDemand](https://www.osc.edu/node/2768) | Web portal for HPC, deployed at nearly 400 centres since 2017 | The distribution channel for Slurm sites |

## Decisions to make next

Twelve decisions shape the first repository. The name, how agents connect, where approvals happen, the front end, how it changes itself, domain support, where the dashboard shows and how a site or an institution joins are settled; the other recommendations are a starting point for discussion.

| Decision | Options | Recommendation |
| --- | --- | --- |
| Name | Decided: HPC Navigator | Command hpcnav. Search the IP Australia, USPTO and WIPO trademark registers (classes 9 and 42) before the repository goes public |
| How agents connect | Decided: the hpcnav command | A Claude skill and an AGENTS.md for Codex from one site pack, recommended settings for both apps, paste mode for chat-only apps. MCP later and optional, only if chat-only users ask for it or with site mode |
| Where approvals happen | Decided: in the agent's chat | A system dialog (fingerprint or password) that `hpcnav approve` shows, for every approval; the agent app's prompt as an extra; the dashboard with a passkey as the alternative (revised October 2026 after spike S-9) |
| What stage 1 builds first | Any order | Guards inside the job and the checkpoint package, the health check, read-only commands with the skill and AGENTS.md, and the dashboard, since none needs the admins |
| Where personal mode runs | CPU workspace in the project; the researcher's laptop | The laptop first, since it uses the researcher's own login; a CPU workspace once the test in Unknowns shows it stays up |
| Front end | Decided: React with TypeScript | Most contributors at other sites will know it; the built files ship inside the Python package |
| Licence | Apache-2.0; MIT; GPL | Apache-2.0, common for research infrastructure and includes a patent grant |
| Support for fields of research | Decided: domain packs | One folder per field (templates, tool profiles, known errors, progress readers, agent knowledge, glossary, images), turned on per user; data first, code by review; bioinformatics first (decided October 2026) |
| How it changes itself | Decided: by the researcher's agent, with one approval | Cluster changes and data additions apply after the shared tests and the researcher's approval, as undoable local overrides offered upstream; new code by review; a protected safety core nothing can change (decided October 2026) |
| Where the dashboard shows | Decided: beside the agent, opened by the agent | The agent's guide has it start the dashboard and show it in its own pane before its first command, so nothing is left for the researcher to start or open; the agent app's prompt for `hpcnav serve` is the one tap (decided 29 October 2026) |
| How a site or an institution joins | Decided: a folder or a page, with no code | A site folder (config and pack) made with `hpcnav site new` and kept on one machine as data until it is reviewed; an institution page for what a university offers; neither runs code unless it is reviewed (decided 30 October 2026) |
| Approval threshold | Any GPU or GPU-hour limit | More than 1 GPU or more than 8 GPU-hours, tuned from use. Since every approval now needs the system dialog, the former higher limit (4 GPUs or 50 GPU-hours) adds no step; whether it should add one is open |

**Next steps**

- [ ] Open the Metrics tab of one of our own jobs in the Run:ai web UI, to see whether researchers see GPU use
- [ ] Call the two Run:ai API endpoints in Unknowns with our own token
- [ ] Send the remaining questions to the Apollo platform team as one ticket
- [ ] Invite a few early users, bioinformatics researchers among them
- [ ] Search the trademark registers for HPC Navigator, choose the licence, and create the repository

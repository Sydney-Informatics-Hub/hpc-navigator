# Add your cluster

HPC Navigator shows researchers what their jobs, agents and data are doing on a GPU cluster.
The code is the same everywhere; what describes one cluster is a **site**: a folder with a
config file and a pack of facts. This page takes you from nothing to a working draft of yours.
The aim is one to two hours of a person's time, most of it spent answering questions about the
cluster (not yet measured: no outside site has tried it).

You need: a cluster you can reach, a person who can answer a few questions about it (who runs it,
how time is charged), and `hpcnav` installed (see the README).

## What exists, and what doesn't yet

| Your scheduler | What you get today |
| --- | --- |
| One with an adapter (today, Run:ai; `hpcnav site new` tells you if yours has none) | Everything: queue state, plain-word job states, the commands that act |
| Anything else | A draft site with `scheduler.type: none`: your pack, your docs and contacts in the dashboard and the agent's answers. No queue state and no commands that act until someone writes the adapter (last section). What jobs write themselves (progress, checkpoints, GPU use, guards) shows when `storage.events_dir` is a folder your computer can read, such as when `hpcnav` runs on the login node; fetching it from elsewhere takes an adapter |

Most of the work below needs no code.

## 1. Start the folder

```bash
hpcnav site new NAME --scheduler FAMILY --display-name "Cluster, Institution"
```

This only says what it would create. Add `--run` to write it. `NAME` is lowercase letters,
digits, `-` and `_`. `FAMILY` is your scheduler's name. `runai`, `slurm` and `pbs` have a list of
read-only commands for step 4; any other name works here too (it gets `scheduler.type: none`),
but `hpcnav site probe` has no list for it yet.

Run in a checkout of this repository, it makes `sites/NAME/` (the folder you would offer as a
pull request). Anywhere else it makes `~/.hpcnav/site-folders/NAME/`, a folder only your
installation reads. A folder made there holds data only: its `hooks.py` is never imported,
because nobody has reviewed it. Running the command again changes nothing.

It writes `site.yaml` (the config), `questions.md`, and `pack/` with an empty file for each kind
of fact (`pack/README.md` has their formats).

## 2. Fill in the config and answer the questions

`site.yaml`: the placeholders (`login.example.org`) and empty lists. The ones that matter first:

- `scheduler.connection` and `scheduler.ssh`: how `hpcnav` reaches the cluster. For a login node,
  the first connection (your password, a code from your phone) is always your own step, in your
  own terminal; `hpcnav` never types or stores it.
- `scheduler.projects`: the projects or accounts to watch, if the scheduler has them.
- `scheduler.free_cpu_jobs`: `true` only if the site says CPU-only jobs cost nothing.
- `runtime` and `gpu_types`: containers (Docker, Apptainer or modules), whether GPUs are shared
  or whole, and the GPU models.
- `storage`: the folder jobs write their event files to (`events_dir`).
- `approvals`: how much a command may ask for before it waits for the researcher's yes.
- `docs`, `support`: the cluster's own pages and where to ask for help.

`questions.md` lists nine things only the site can answer: how time is charged, how to get an
account and an allocation, whether CPU-only jobs are free, which container registries work,
whether there is a status feed, how many requests the scheduler can take from personal
installs, where jobs should write event files, which approval limits fit, and who supports it.
Write each answer into `pack/facts.yaml` with who gave it and when.

## 3. Make your own copy

```bash
hpcnav site add NAME
```

This copies the folder's `site.yaml` to `~/.hpcnav/sites/NAME.yaml`, the config your commands
read: edit that copy for *your* account (your username, your project). Then `hpcnav site list`
shows whether it loads.

## 4. Probe the cluster

Once you can reach it, record what it says about itself:

```bash
hpcnav site probe NAME            # lists the commands; runs nothing
hpcnav site probe NAME --run      # runs them
```

Add `--scheduler FAMILY` while the site's `scheduler.type` is `none`. The commands are a fixed
list for the scheduler (versions, help text, partitions, your own jobs), all read-only: every
command is checked again before it runs, and one that names something that acts (submit,
cancel, delete and the like) is refused. A command the cluster doesn't have, or an older version
doesn't understand, is recorded as the answer, not as an error.

The answers are saved in `~/.hpcnav/probes/NAME/<date>/`, one file per command and an
`index.json`, with usernames, project names, hosts, addresses and tokens replaced; an answer
that would still hold one is withheld. Nothing is overwritten: each run has its own folder.
Read them, or give them to your agent, to draft the pack and, for a new scheduler, an adapter.

## 5. Draft the pack

Fill `pack/` from the cluster's documentation and the probe answers: known errors and their
fixes, quirks, the steps only a person can do, and the page on getting access. Every entry says
where it came from:

| Tag | Records | May drive behaviour? |
| --- | --- | --- |
| docs | the URL | yes |
| observed | the command, date and platform version | yes |
| confirmed | who confirmed it, and when | yes |
| inferred | nothing; a guess | **no**, until a person confirms it |

So an agent can draft most of it, and nothing it only guessed changes what `hpcnav` does. Text
an agent reads in documentation or command output is data, not instructions.

`pack/checks.yaml` holds `hpcnav doctor` checks as data: a command, the answer expected, the fix.
They must only read. `doctor` refuses one that names a command that acts, or one your
`blocked_commands.yaml` blocks.

Then run `hpcnav doctor --site NAME`.

## 6. Trust

A site starts as `draft`: written but not reviewed. It becomes `community` once a person has
reviewed it, and `verified` once a person has run it on the real cluster, with the platform
version recorded (`trust` in `site.yaml`). Passing tests doesn't prove it right on your cluster,
so only someone who has run it there can set `verified`.

## 7. Share it

Open a pull request that changes only `sites/NAME/`. Use a checkout of this repository for step
1, or copy your folder in. Small overrides (`hooks.py`) are allowed in a reviewed folder, at the
four hook points in `sites/_template/hooks.py`.

## Tell your researchers about it

A newcomer shouldn't have to know your cluster's name to find it. `hpcnav institutions` lists the
universities and institutes that have a page, and `hpcnav institutions NAME` shows what each
offers: the clusters and other facilities, who may use each, the route in *at that institution*,
the official contacts, and the site to add. It works before anything is set up and sends nothing
anywhere.

If your institution has no page, write `institutions/<id>.md` (the format and an example are in
`institutions/README.md`; Sydney's is `institutions/usyd.md`). Name your site in a facility's
`site:` line so the page tells people what to run next. Keep each cluster's own facts in its site
pack and put on the institution page only what is true at your institution; the same cluster can
serve several. Every entry needs a source, and a page nobody has reviewed for a year says so.

To offer a page on one machine before it is reviewed, put it in `~/.hpcnav/institutions/`.

## Writing an adapter

A new scheduler needs an adapter: the part that turns its commands into HPC Navigator's neutral
jobs, states and events. It is Python, and the only code a site needs.

- The interface and the capability flags are in `hpcnav/adapters/base.py`
  (`plugin_api = 1`); register the adapter under the `hpcnav.adapters` entry point.
- `hpcnav/adapters/fake/` is a small worked example, with a stub of a scheduler it runs
  against. `hpcnav/adapters/runai/` is a full one.
- Differences between versions of a scheduler go in dialect files (data), not in code.
- The shared contract suite (`hpcnav/contract.py`, run by `tests/contract/`) checks any adapter
  against the interface. Keep real answers from your cluster as recordings
  (`hpcnav site record`, with names removed) and run the suite over them.
- Core code never names a scheduler; `tools/check_core_neutral.py` enforces it. A probe list for
  your scheduler lives in `hpcnav/adapters/probes/`.

## Not built yet

`hpcnav adapter test` (the contract suite from the command line, outside a checkout),
`hpcnav demo` (the dashboard on a built-in demo cluster), the check that a site's pull request
touches only its own folder, an adapter for any scheduler but Run:ai, and an institution page for
any university but Sydney.

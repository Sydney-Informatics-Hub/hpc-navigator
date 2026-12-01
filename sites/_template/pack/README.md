# Site pack

What HPC Navigator and AI agents need to know about this cluster that is not true of every
cluster. One file per kind, each a YAML list; every entry says where it came from:

| Tag | Records | May drive behaviour? |
| --- | --- | --- |
| docs | the URL | yes |
| observed | the command or evidence, date and platform version | yes |
| confirmed | who confirmed it, and when | yes |
| inferred | nothing; a guess | no, until a person confirms it |

Start with `facts.yaml` and `errors.yaml`, from the site's own documentation (tag `docs`). Mark
what you only guessed as `inferred`; it is shown but changes nothing until a person confirms it.
The files are data, never code, and every entry needs an `id` (lowercase letters, digits, `_`,
`.` and `-`) and a `source`.

- `facts.yaml`: platform facts. `{id, statement, source}`
- `errors.yaml`: error to cause to fix, matched against log tails. `{id, pattern (a regular
  expression), cause, fix, source}`
- `quirks.yaml`: behaviours the tools must handle. `{id, behaviour, what_to_do, source}`
- `human_steps.yaml`: steps only the researcher can do (sign-in, VPN, storage requests). `{id,
  step, why, command (optional), source}`
- `checks.yaml`: simple `hpcnav doctor` checks. `{id, title, command: [argv], expect:
  {returncode, stdout_contains}, fix, source}`. The command must only read: `doctor` refuses one
  that names a command that acts (submit, delete, cancel and the like).
- `blocked_commands.yaml`: the scheduler commands that act, which agent settings deny so agents
  go through `hpcnav`. `{id, pattern, prefixes, why, source}`
- `access.md`: how to get an account and an allocation, who to ask, the allocation rounds
- `howto/*.md`: how-to pages the agent reads when a task needs them (the site's resources,
  workspaces, storage, maintenance and the like): Markdown with front matter `{id, title,
  when, source}`, the id matching the file name. Put a fact the code needs in the YAML
  files instead, and refer to it from the page. Act through `hpcnav` in every recipe.
- `setup.yaml`: what `hpcnav setup` asks a researcher who adds this site; each answer fills one
  field of their copy of `site.yaml`. `{id, field, ask, help (optional), default (optional),
  pattern (optional), source}`. `field` is one of `scheduler.projects`, `scheduler.ssh.user`,
  `storage.claim`, `storage.mount`, `storage.workdir`, or `transfer.remotes.NAME.host` or
  `.user`: never approvals, limits or blocked commands. A default can use an earlier answer,
  such as `pvc-{project}`; a question with a default isn't asked unless its source is
  `inferred`, when the default is only offered. `pattern` is a regular expression the answer
  must match

`hpcnav site new` made this folder from the template; `questions.md`, next to `site.yaml`, lists
what only the site can answer. See `docs/add-your-site.md` in the HPC Navigator repository.

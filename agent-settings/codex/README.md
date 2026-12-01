# Codex: recommended settings

Checked against OpenAI's documentation and the openai/codex source on 2026-10-20
(learn.chatgpt.com/docs/agent-configuration/rules, /agent-approvals-security,
/agent-configuration/agents-md; openai/codex at commit 8196bcdc). Rules are marked experimental
by OpenAI.

- **Rules** (`~/.codex/rules/*.rules`, Starlark): `prefix_rule(pattern=[...], decision=...)` on
  literal tokens in order; a nested list means any one of them; the strictest matching rule
  wins (forbidden > prompt > allow). `allow` also runs the command outside Codex's sandbox, which
  `hpcnav`'s read commands need to reach the cluster. Check the file with
  `codex execpolicy check --pretty --rules ~/.codex/rules/hpcnav.rules -- hpcnav jobs --json`.
- **A `prompt` rule never runs a command silently**, but with `approval_policy = "never"` or
  `--yolo` it becomes a block, and a PermissionRequest hook or the auto-review subagent
  (`approvals_reviewer = "auto_review"`, `--approve-for-me`) can answer it in the researcher's
  place (source, not documented). So for `hpcnav approve` (Stage 2): **don't use auto-review or
  approval hooks**, or approval will need the system dialog as well (spike S-9).
- **Shell wrappers:** `bash -lc 'a && b'` is split into commands; a script with redirection,
  variables or substitutions is matched as one command, so it gets past prefix rules.
- **Tested 2026-10-20 (spike S-9), Codex in the ChatGPT app:** rules in a project's
  `.codex/rules/` were not loaded (an untrusted folder): **install them in `~/.codex/rules/`**
  and restart the app. Installed there, the forbidden rule blocked `runai training submit`, but
  the prompt rule did **not** stop `hpcnav approve ...`: it ran with no prompt in the default
  approvals. So in Codex the app's prompt is not the approval either.
- **AGENTS.md:** read from `~/.codex/AGENTS.md`, then from the repository root down to the working
  folder; at most 32 KiB in all (this one is about 28 KiB). The how-to pages, the known errors
  among them, are kept out of it, in `~/.codex/hpcnav-apollo/`, which it names by path.
- **HPC Navigator records the app** from `CODEX_THREAD_ID`, `CODEX_SESSION_ID` or `CODEX_CI`
  (source only, undocumented: to be confirmed in Codex).
- Codex is included in ChatGPT Free, Go, Plus, Pro, Business, Edu and Enterprise plans
  (learn.chatgpt.com/docs/pricing); in Edu and Enterprise workspaces admins control access.

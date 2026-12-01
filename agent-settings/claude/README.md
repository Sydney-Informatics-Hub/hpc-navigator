# Claude: recommended settings

Checked against Anthropic's documentation on 2026-10-20 (code.claude.com/docs/en/permissions,
/permission-modes, /settings, /env-vars). Tagged *docs* unless marked otherwise.

- **Rules** are evaluated deny, then ask, then allow; the first match decides, and a deny in any
  settings file wins. `Bash(hpcnav jobs *)` matches `hpcnav jobs` with or without arguments.
- **`ask` prompts in every permission mode**, `bypassPermissions` and auto mode included, except
  `dontAsk`, which denies the call instead. Two documented exceptions can skip an ask rule: an
  installed mod's `tool.check` approval (outside managed or Team/Enterprise settings), and
  `autoAllowBashIfSandboxed` for a bare `Bash` ask rule (not for these command-specific ones).
  **Tested 2026-10-20 (spike S-9):** the Claude Code CLI 2.1.274 honoured the ask rule in
  manual, acceptEdits, auto and bypassPermissions (and denied in dontAsk). In **Claude
  Desktop's Code tab**, in Ask permissions mode, the same rule was **skipped**: `hpcnav approve
  ...` ran without a prompt, while the deny rule still blocked. So the app's prompt is never the approval:
  `hpcnav approve` shows a system dialog (fingerprint or password) every time (Stage 2).
- **Project settings:** `allow` rules in a project's `.claude/settings.json` apply only after you
  trust the folder; `ask` and `deny` apply regardless. User settings (`~/.claude/settings.json`)
  apply everywhere. The desktop app reads the same files as the CLI.
- **Denies** catch compound commands (`cd x && runai training submit ...`), subshells and leading
  `FOO=bar` or `timeout`, but not `bash -c "..."`, a full path such as `~/.runai/bin/runai`,
  `env runai ...` or a script that calls the CLI.
- **HPC Navigator records the app** from `CLAUDE_CODE_CHILD_SESSION` (docs) and
  `CLAUDE_CODE_ENTRYPOINT` (`claude-desktop` in the Code tab: observed, undocumented), and the
  session from `CLAUDE_CODE_SESSION_ID`.

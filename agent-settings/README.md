# Agent files and recommended settings

Generated for Apollo by `hpcnav agent-files --site apollo --no-domains --out agent-settings`:
don't edit these files; change `agent-guide/generic.md` or `sites/apollo/pack/` and regenerate (how-to pages: `agent-guide/howto/` and the pack's `howto/`; `hpcnav setup` installs them, and `hpcnav agent-files --install` again after a change)
(a test fails if they drift). For another site, run the same command with `--site`. Your own
copy, made without `--no-domains`, also carries the domain packs you turned on
(`hpcnav domain on NAME`), such as bioinformatics.

| File | For | Install |
| --- | --- | --- |
| `claude/skills/hpcnav-apollo/` | Claude (Claude Desktop's Code tab, Claude Code): `SKILL.md`, how-to pages under `howto/` and two measuring scripts under `scripts/` | Copy the folder to `~/.claude/skills/` (all your projects) or `<project>/.claude/skills/` |
| `claude/settings.json` | Claude permission rules | Merge into `~/.claude/settings.json` or `<project>/.claude/settings.json` |
| `codex/AGENTS.md` | Codex | `~/.codex/AGENTS.md` (all projects), or the repository root |
| `codex/rules/hpcnav.rules` | Codex command rules | `~/.codex/rules/hpcnav.rules`, then restart Codex |
| `codex/hpcnav-apollo/` | The same how-to pages and scripts, which `AGENTS.md` names by path | `~/.codex/hpcnav-apollo/` |

Chat-only apps (ChatGPT's chat, Claude's chat): no files; paste the output of
`hpcnav jobs --for-chat` or `hpcnav what-changed --for-chat` into the chat.

**What the settings can and cannot do.** They allow `hpcnav`'s read commands, ask before its
commands that change something (always for `hpcnav approve`, from Stage 2: an extra prompt; the
approval itself is a system dialog, fingerprint or password, that `hpcnav approve` shows, because
both desktop apps skipped the app's prompt in testing), and deny the scheduler's own commands that act. Denies cover the usual
forms only: a full path to the CLI, `bash -c "..."`, or flags before the subcommand get past them
in both apps. An agent with a shell runs as the researcher; the settings make the safe path the
easy one, they are not a security boundary.

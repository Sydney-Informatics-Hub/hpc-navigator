---
id: agent-pitfalls
title: Shell pitfalls that cost agents time
when: running shell commands on macOS (zsh), inspecting a submit script, or reading a command's success through a pipe
source: {tag: docs, url: "https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide/blob/89b25e5/ai-agents/APOLLO_AGENT_GUIDE.md", note: "Appendix A"}
---
None of these is the cluster's fault, but each cost a session real time (*verified* 2026-10-01).

## macOS's default shell is zsh, not bash

- `for f in $LIST` and `set -- $pair` don't split words. Use `${=LIST}`, or put the logic in a
  bash script and run it with `bash`.
- A word starting with `=` is expanded as a command's path (`=foo` becomes `/usr/bin/foo`), so
  quote it. A line of `=====` as a separator fails with "not found".
- `cat -A` doesn't exist; use `cat -v`.
- There is no `timeout`. Run the command in the background and kill it after a sleep.

## Never run a submit script to see what it does

`bash -x submit_script.sh | head` runs the script, and the job is submitted. Read the script,
or check its syntax with `bash -n`. Submitting is `hpcnav submit`'s job anyway.

## Don't hide exit codes behind pipes

`script | tail -2` reported success for a copy that had aborted: the pipe's code is `tail`'s.
Capture the code first: `${PIPESTATUS[0]}` in bash, `${pipestatus[1]}` in zsh, or
`set -o pipefail`. `hpcnav` commands give their own exit codes (0 fine, 1 warnings, 2 failed,
3 waiting for approval), so don't pipe them before reading the code; use `--json` instead.

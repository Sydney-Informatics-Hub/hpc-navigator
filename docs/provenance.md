# Provenance

What HPC Navigator took from the onboarding-guide repository
(`Sydney-Informatics-Hub/gpu-cluster-onboarding-guide`, local copy at
`/Users/seb/Projects/Apollo/gpu-cluster-onboarding-guide`), and from where.

| Date | What | From | Commit |
| --- | --- | --- | --- |
| 2026-10-20 | `sites/apollo/pack/` quirks, human steps and facts, with their evidence codes and dates | `ai-agents/APOLLO_AGENT_GUIDE.md` §1–§3, §8, §9 and `guide_and_skill_improvement_list.md` (P1–P10, D3) | `50290a1` |
| 2026-10-20 | `sites/apollo/site.yaml` `cli_paths` (`~/.runai/bin`) | `APOLLO_AGENT_GUIDE.md` §3 | `50290a1` |
| 2026-10-20 | The style of `adapters/fake/slurm_stub.py` (state folder, calls log, behaviour by environment) | `ai-agents/tests/fakes/runai_stub.py` (no code copied) | `50290a1` |
| 2026-10-20 | `wrappers/hpcnav-run` and `hpcnav_job/run.py`: TERM forwarding, the FIFO log tee, done-marker, exit-0 rule and messages | `ai-agents/scripts/train_wrapper.sh` (bash adapted; Python rewritten to match) | `50290a1` |
| 2026-10-20 | `hpcnav_job/checkpoint.py` and `stop.py`: atomic save, resume from the newest that loads, SIGTERM flag and exit 143 | `ai-agents/GPU_EFFICIENCY_GUIDE.md` §7.5–7.7 (design, no code copied) | `50290a1` |
| 2026-10-20 | `adapters/runai/ledger.py`: `runai_window`, `find_gpu`, `interpret_gpu`, `merge_windows`, `parse_iso`, `as_number`, `get_path` and their constants, **verbatim** | `ai-agents/scripts/gpu_ledger.py` | `50290a1` |
| 2026-10-20 | `tests/fixtures/runai/2.25/describe/frac-done.json`, `crashloop.json` (real 2.25 captures; workload name changed) and all of `tests/fixtures/runai/2.24/describe/` (synthetic, unchanged) | `ai-agents/tests/fixtures/runai_describe_*.json` | `50290a1` |
| 2026-10-20 | Tolerant reading of `list --json` (candidate keys) and the VPN, sign-in and logs-race error strings | `ai-agents/scripts/_apollo_lib.sh` | `50290a1` |
| 2026-10-20 | `verdicts/watch.py`: the verdict logic and thresholds, **verbatim** (CLI dropped); `tests/test_verdicts_ported.py`: its `Verdicts` tests, verbatim but for the import | `ai-agents/scripts/gpu_watch_verdict.py`, `ai-agents/tests/test_gpu_watch.py` | `50290a1` |
| 2026-10-20 | `sites/apollo/hooks.py`: throwaway-job prefixes `peek-` and `script-` | `ai-agents/scripts/apollo_cleanup.sh` | `50290a1` |
| 2026-10-20 | `sites/apollo/pack/errors.yaml` | `APOLLO_AGENT_GUIDE.md` §9 error table | `50290a1` |
| 2026-10-20 | `tests/fixtures/runai/2.25/describe/demo-*-real.json`, list fixtures' real shape | Live, read-only captures of the user's own workloads on Apollo, scrubbed | — |

Still to port: for the Stage 2 submit path, the submission logic of `_apollo_lib.sh`.

Third-party starting points:

| Date | What | Source |
| --- | --- | --- |
| 2026-10-20 | `web/` scaffold | `create-vite@9.2.1`, template `react-ts`; then trimmed and ESLint added |

# Contributing

- **Branches and pull requests only.** Never commit to `main` directly; every change is
  reviewed. `main` is protected once the repository is published.
- **Before you push:** `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run mypy` and `uv run python tools/check_core_neutral.py` (or install the hooks:
  `uv run pre-commit install`). For `web/`: `npm run lint`, `npm run typecheck`, `npm test`.
- **Core stays scheduler-neutral.** Code in `packages/hpcnav/src/hpcnav/` outside `adapters/`
  never imports an adapter or a site folder and never names a scheduler; a check enforces it.
  If a change only makes sense for one scheduler, it belongs in that adapter or behind a
  capability flag.
- **The four contracts** (`schema/events/v1`, `schema/site/v1`, `schema/jobspec/v1`, and
  `adapters/base.py` with `plugin_api = 1`) only grow within a major version: new optional fields
  and new capability flags are fine; anything renamed or removed gets two releases of warnings
  first. People design contract changes; propose them in an issue.
- **Every fact in a site pack says where it came from** (docs, observed, confirmed, inferred).
  Inferred facts never drive behaviour until a person confirms them.
- **Domain packs** (`domains/<name>/`, one per field of research) are data, reviewed by the
  owners named in their `domain.yaml`: templates, tool profiles, known errors, a glossary,
  images, `readers.yaml` and `agent.md`, every entry with its source. A pack holds only those
  files, never approvals, limits or blocked commands. A tool profile changes a verdict only once
  measured on the cluster (`observed`) or `confirmed`. Progress readers are code, reviewed like
  any other, in `hpcnav.readers` (or a package's `hpcnav.progress_readers` entry point); after
  changing a pack's models, refresh `schema/domain/v1/` with `uv run python -m hpcnav.domains`.
- **Cluster rules:** CPU-only throwaway jobs are free; any GPU request
  needs the user's OK with a GPU-hour estimate; any delete needs the user's OK and data is never
  deleted; credentials are the user's and never appear in code, logs, events, fixtures or output.
- **Record what you verify** on a real cluster in the pull request (cluster, versions, what ran
  and what you saw), and what you port from
  the onboarding guide in `docs/provenance.md`.

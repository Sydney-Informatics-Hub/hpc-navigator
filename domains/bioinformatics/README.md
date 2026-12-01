# Bioinformatics domain pack

Support for bioinformatics on the cluster, turned on by each researcher for themselves:
`hpcnav domain on bioinformatics`. It adds knowledge and starting points, never rules: it
can't change approvals, limits, the stop rule, deletes, transfer roots or restricted mode, and
its templates still go through `hpcnav submit` and its approval limits.

| File | What it holds |
| --- | --- |
| `domain.yaml` | Name, owners, plugin API, and the templates with their sources |
| `templates/` | Starter job specs: Nextflow in one job, Dorado, AlphaFold3 (two steps), ColabFold, scvi-tools |
| `profiles.yaml` | The GPU use to expect from each tool. All `inferred` until measured on Apollo: shown, not applied |
| `errors.yaml` | Known errors of these tools, with cause and fix |
| `readers.yaml` | Which progress reader reads which file (Nextflow's trace, Dorado's summary) |
| `glossary.yaml`, `images.yaml` | Hover definitions, and suggested images (not yet tested on Apollo) |
| `agent.md` | What the agent files add while the pack is on |

Every entry records its source (`docs`, `observed`, `confirmed`, `inferred`). To confirm a tool
profile, measure the tool on the cluster (its jobs' verdict evidence shows GPU busy and memory),
then change its source to `observed` with the date and platform, or `confirmed` with who and
when. Contributions: CONTRIBUTING.md, "Domain packs".

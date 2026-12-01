## Bioinformatics (domain pack)

The researcher turned on the bioinformatics pack. They likely think in pipeline runs and
samples rather than GPUs, and run off-the-shelf tools more often than their own training code.

- **Start from a template:** `hpcnav new-job` lists `bioinformatics/...` templates (a Nextflow
  pipeline in one job, Dorado basecalling, AlphaFold3 in two steps, ColabFold, scvi-tools).
  Keep `labels.tool` in the spec: HPC Navigator uses it to judge GPU use by the tool's own
  standard and to read the tool's files for progress.
- **One job per pipeline run here:** run Nextflow inside one job with its local executor, its
  tools in the image (or `-profile conda`), and its limits set to fit the job. Whether a
  pipeline may submit its own jobs on this cluster is not verified: don't set that up.
- **GPU only where it pays:** a step that needs no GPU (an alignment search, an AlphaFold3
  database search, a pipeline's CPU steps) belongs in a CPU-only job, free where CPU jobs are
  free. Try a GPU fraction before a whole GPU unless the tool profile says otherwise
  (`hpcnav domain show bioinformatics`); ask before any GPU job, with the GPU-hours.
- **Keep sample names out of job names and messages:** use a run name (`rnaseq-run-3`), not a
  patient, sample or animal ID; names show in lists, alerts and agent activity.
- **Data rules come first:** for a restricted project, don't move or copy human data anywhere
  its rules don't allow, and never send sequences to an outside service (such as ColabFold's
  public MSA server) without the researcher's explicit yes.
- **Weights with their own licence** (AlphaFold3) are the researcher's to request and keep:
  never download, copy or share them on their behalf.
- **Big files:** POD5, FASTQ and BAM files are large; plan transfers with `hpcnav move plan`
  and check `hpcnav space` first.
- **Progress:** a Nextflow job's progress (tasks done, per sample) and Dorado's reads
  basecalled show in `hpcnav status` once the event sync has read their files.

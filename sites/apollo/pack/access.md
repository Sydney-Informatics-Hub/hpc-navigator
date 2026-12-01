---
# What code reads (WP2.6): allocation rounds and contacts, each with its source. Apollo is
# fee-for-service, billed to the project's codes, so the guide describes no allocation rounds
# and the "round closing soon" alert never fires here.
rounds: []
contacts:
  - id: sih
    name: Sydney Informatics Hub (SIH)
    about: runs Apollo; project set-up, storage exports, rates and billing, faults
    url: https://sydneyuni.atlassian.net/wiki/spaces/RC/pages/3579674625/GPU+Cluster
    source: {tag: docs, url: "https://sydney-informatics-hub.github.io/gpu-cluster-onboarding-guide/notebooks/cluster_intro.html", note: "the guide's introduction"}
  - id: dashr
    name: Researcher Dashboard (DashR)
    about: where a project gets Apollo access, its members and its billing codes
    url: https://dashr.sydney.edu.au/projects
    source: {tag: docs, url: "https://sydney-informatics-hub.github.io/gpu-cluster-onboarding-guide/notebooks/cluster_intro.html"}
---
# Access and allocations: Apollo

How to get onto Apollo, the University of Sydney's GPU cluster, and how its GPU time is paid for.
Each fact says where it comes from: *docs* (the onboarding guide or SIH's pages), *observed* (seen
on the cluster) or *inferred* (a guess, to check). From the onboarding guide, commit `50290a1`.

## Getting access

- **Access is per DashR project, not per person.** A Chief Investigator or project
  administrator enables Apollo for a project in the Researcher Dashboard; every member of that
  project then gets in, to its compute *and* its storage. Decide who is in the project first.
  *(docs: guide §7.1; [SIH: Apollo, set up a project](https://sydneyuni.atlassian.net/wiki/spaces/RC/pages/4794843139/Apollo+-+set+up+a+project))*
- **The steps, all the researcher's own:** *(docs: guide §7.1)*
  1. Go to <https://dashr.sydney.edu.au/>; use a project that fits, or create a new one (SIH
     suggests a new one if none fits a group's Apollo access).
  2. In the project's **Data Services** tab, turn on **Apollo GPU Cluster** under **Computing
     Platforms** and choose "Add details".
  3. Give the **billing codes**: they are required.
  4. Complete the **onboarding form**.
- **Then a provisioner does the rest:** a Run:ai project named after the DashR shortcode, the
  groups for single sign-on, every project member added, and the project's own storage (a PVC,
  1 TB by default). *(docs: guide §7.1)*
- **It isn't instant.** Until it finishes, <https://gpu.sydney.edu.au/> may say "you do not have
  the required permissions": wait and try again. *(docs: guide, Login page and §7.1)*
- **Watch for:** a DashR shortcode must start with a lower-case letter for Run:ai (one of digits
  only can make provisioning fail); a member from a sanctioned country must be disclosed to SIH,
  and limits what the project can use. *(docs: guide §7.1)*
- **Signing in:** on the university network or the VPN, at <https://gpu.sydney.edu.au/>, with
  your UniKey; for the command line, `runai login` in your own terminal. *(docs: guide, Login
  page)*

## Paying for GPU time

- **Apollo is fee-for-service:** use is billed to the billing codes the project gave. Rates are
  subsidised for USyd researchers, and each Chief Investigator has a limited free tier for
  trying it out. SIH's "Apollo – rates and billing" page has the rates. *(docs: guide §5, §7.1)*
- **No allocation rounds** are described: there is nothing to apply for by a date. *(docs: guide
  §5 and §7.1 describe billing, not rounds)*
- **CPU-only jobs are free** against GPU time; a GPU is charged from the moment it is allocated,
  image pulls and idle time included. *(docs: guide §5)*
- **The scheduler doesn't enforce a project's budget,** so keep count: `hpcnav allocation` (set
  `allocation.gpu_hours` in your site config) and `hpcnav report gpu-hours`. *(docs: guide §5)*
- Whether a GPU fraction is charged as a fraction or as a whole GPU is **not known**.
  *(inferred; spike S-6 will check)*

## Storage

- Each project's PVC is shared by every project member and is **not backed up**: keep the
  originals elsewhere (RDS). *(docs: guide §4 and §7)*
- Joining someone else's project gives you their storage, with a permission trap: see guide §7.2.
  *(docs: guide §7.2)*
- Moving data: Globus between RDS and Apollo where SIH exported the project's folder, otherwise
  sftp from a data-transfer workspace. *(docs: guide §6.7)*

## For an allocation application or a grant report

- `hpcnav report usage --for-application` gives GPU-hours by month, how busy the GPUs were, the
  jobs run and their run records, as CSV and a short summary.
- `hpcnav report gpu-hours` gives GPU-hours per project and month.

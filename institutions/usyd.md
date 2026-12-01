---
institution: usyd
name: University of Sydney
updated: 2026-10-30
facilities:
  - id: apollo
    name: Apollo
    kind: gpu
    about: >-
      The University's GPU cluster (NVIDIA H200 GPUs, scheduled with Run:ai), run by the Sydney
      Informatics Hub (SIH).
    eligible: >-
      Researchers in a DashR project that has Apollo switched on. Access is per project, not per
      person: a Chief Investigator or project administrator enables it, and every member of the
      project then gets in.
    access: >-
      In DashR (https://dashr.sydney.edu.au/) open or create a project, turn on Apollo GPU Cluster
      under Data Services, Computing Platforms, give the billing codes (required) and complete
      the onboarding form. A provisioner then creates the project's Run:ai project, its groups and
      its storage; this is not instant. Sign in at https://gpu.sydney.edu.au/ on the university
      network or the VPN with your UniKey, and run `runai login` in your own terminal for the
      command line. Apollo is fee-for-service, billed to the project's codes at subsidised rates,
      and each Chief Investigator has a limited free tier to try it.
    site: apollo
    url: https://sydneyuni.atlassian.net/wiki/spaces/RC/pages/3579674625/GPU+Cluster
    source:
      tag: docs
      url: https://github.com/Sydney-Informatics-Hub/gpu-cluster-onboarding-guide/blob/89b25e5/ai-agents/APOLLO_AGENT_GUIDE.md
      note: guide §5, §7.1 and the Login page, as in sites/apollo/pack/access.md
  - id: rds
    name: Research Data Store (RDS)
    kind: storage
    about: >-
      The University's research data storage. Apollo's own project storage is shared by the
      project's members and is not backed up, so keep the originals on RDS.
    access: >-
      How a project gets RDS is not recorded here yet. Moving data between RDS and Apollo: Globus
      where SIH has exported the project's folder, otherwise sftp from a data-transfer workspace
      (`hpcnav move` plans and does either).
    source:
      tag: docs
      url: https://sydney-informatics-hub.github.io/gpu-cluster-onboarding-guide/notebooks/data_transfer.html
      note: guide §4, §6.7 and §7
contacts:
  - id: sih
    name: Sydney Informatics Hub (SIH)
    about: runs Apollo; project set-up, storage exports, rates and billing, faults
    url: https://sydneyuni.atlassian.net/wiki/spaces/RC/pages/3579674625/GPU+Cluster
    source:
      tag: docs
      url: https://sydney-informatics-hub.github.io/gpu-cluster-onboarding-guide/notebooks/cluster_intro.html
      note: the guide's introduction
  - id: dashr
    name: Researcher Dashboard (DashR)
    about: where a project gets Apollo access, its members and its billing codes
    url: https://dashr.sydney.edu.au/projects
    source:
      tag: docs
      url: https://sydney-informatics-hub.github.io/gpu-cluster-onboarding-guide/notebooks/cluster_intro.html
---
# Research computing at the University of Sydney

What researchers here can use, as far as this page has been checked against the University's own
pages. Every entry above says where it came from; a guess is marked `inferred` and never relied on.

## Which one for what

- **Training or running a model on a GPU:** Apollo.
- **Keeping research data:** RDS. Apollo's storage is for working data.

## Next steps

For Apollo: `hpcnav site add apollo`, put your project and storage in the config it writes, then
`hpcnav access` for the full steps, who to ask and what it costs.

## Not listed yet

Other facilities (a faculty's own cluster, or national ones such as NCI and Pawsey) are not
recorded here. If you use one, add it with its source: see `institutions/README.md`.

# Apollo site pack

Level 1 of the site (§5B.1): what HPC Navigator and agents need to know about Apollo that is not
true of every cluster. One file per kind, each a YAML list; every entry says where it came from:

| Tag | Records | May drive behaviour? |
| --- | --- | --- |
| docs | the URL | yes |
| observed | the command or evidence, date and platform version | yes |
| confirmed | who confirmed it, and when | yes |
| inferred | nothing; a guess | no, until a person confirms it |

Evidence codes (P1, P2, ...) are those of the onboarding guide's improvement list.
Sources: `ai-agents/APOLLO_AGENT_GUIDE.md` in the onboarding-guide
repository (sections cited). Facts observed before 2026-10-08 were taken on Run:ai 2.24 with
driver 550 and need re-checking on 2.25.

- `quirks.yaml`: behaviours the tools must handle
- `human_steps.yaml`: steps only the researcher can do
- `facts.yaml`: platform facts the code depends on
- `errors.yaml`: error -> cause -> fix, matched against log tails (seeded from guide §9 in WP1.4)
- `checks.yaml`: simple doctor checks written as data (WP1.6)

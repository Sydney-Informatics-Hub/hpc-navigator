# Institution pages

One page per university or institute, `institutions/<id>.md`: what its researchers can use and
how to get in, so a newcomer can see their options before setting anything up
(`hpcnav institutions`). A cluster's own facts stay in its site pack (`sites/<name>/pack/`); this
page holds what is true *at this institution* (who may use it, the route in) and points to the
site if HPC Navigator has one.

A page is YAML front matter, then Markdown for people and agents:

```yaml
---
institution: example            # the file name without .md
name: Example University
updated: 2026-10-30             # when a person last checked it against the institution's pages
facilities:
  - id: example-gpu             # lowercase letters, digits, - _ .
    name: Example GPU cluster
    kind: gpu                   # gpu | cpu | storage | cloud | other
    about: What it is and who runs it.
    eligible: Who may use it here.
    access: The route in, in a short paragraph.
    site: example-gpu           # an HPC Navigator site, if there is one (`hpcnav site new`)
    url: https://example.edu/gpu
    source: {tag: docs, url: https://example.edu/gpu}
contacts:
  - {id: helpdesk, name: Research computing, about: accounts and faults,
     url: https://example.edu/help, source: {tag: docs, url: https://example.edu/help}}
---
```

Every entry has a `source`: `docs` (a URL), `observed` (date), `confirmed` (who, date) or
`inferred` (a guess, shown but never relied on). Official contacts only, no personal data. A page
nobody has reviewed for a year says so when shown.

To offer a page on one machine before it is reviewed, put it in `~/.hpcnav/institutions/`. To
share it, open a pull request that adds only `institutions/<id>.md`.

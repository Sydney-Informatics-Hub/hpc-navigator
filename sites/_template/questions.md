# Questions only the site can answer

An agent can draft most of a site folder from the site's docs and read-only probes (§5B.7). These
need a person at the site. Record each answer as a fact in `pack/facts.yaml`, tagged `confirmed`
with who answered and when.

1. How is GPU time charged? Is a fraction or MIG slice charged as itself or as a whole GPU?
2. How do researchers get an account and an allocation? Who do they contact? When are the rounds?
3. Are CPU-only jobs free against the allocation? On the login node, what may a user run?
4. Which container registries can jobs pull from? Docker images, Apptainer, or modules?
5. Is there a machine-readable feed for maintenance and status notices?
6. What request rate can the scheduler's control plane or login nodes take from personal installs?
7. Where should jobs write HPC Navigator's event files (a shared folder jobs and login nodes see)?
8. Which approval limits and safety defaults should apply here?
9. Support contacts and links to the site's own documentation.

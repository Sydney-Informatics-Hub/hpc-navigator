"""What ``hpcnav site probe`` runs for each scheduler family (§5B.4).

One module per family, registered under the ``hpcnav.probes`` entry point, so core finds it by
name and never names a scheduler. A module declares ``plugin_api = 1``, ``CONNECTION`` (how a
cluster of this family is usually reached), ``PROGRAMS`` (the only commands its probes may
start) and ``PROBES``, a fixed list of read-only commands: versions, help text, partitions, the
person's own jobs. A site can't add to it; a test checks every command, and core checks each
again before it runs (``hpcnav.site.safe``).

These lists come before the adapter for a family: they are how its commands and fields are
first recorded.
"""

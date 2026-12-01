"""Dorado's sequencing summary (``dorado summary``): reads basecalled, per barcode when the run
was demultiplexed. A tab-separated table, one line per read, with a ``read_id`` column, and
``barcode_arrangement`` after demultiplexing. Docs: https://github.com/nanoporetech/dorado
"""

from __future__ import annotations

from collections import Counter

from hpcnav.readers import Group, Reading, table


class DoradoSummary:
    plugin_api = 1
    name = "dorado_summary"

    def read(self, text: str) -> Reading | None:
        head, rows = table(text)
        if "read_id" not in head:
            return None
        rows = [r for r in rows if r[head.index("read_id")].strip()]
        groups: list[Group] = []
        if "barcode_arrangement" in head:
            at = head.index("barcode_arrangement")
            counts = Counter(r[at].strip() or "unclassified" for r in rows)
            groups = [Group(name, n) for name, n in sorted(counts.items())]
        return Reading(done=len(rows), unit="reads basecalled", groups=groups)


READER = DoradoSummary()

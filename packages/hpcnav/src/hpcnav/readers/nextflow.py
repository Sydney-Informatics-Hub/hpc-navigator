"""Nextflow's trace file (``-with-trace``, or ``trace.enabled = true``): tasks done, per sample.

The trace is a tab-separated table, one line per task attempt as it ends, with a header naming
the columns (``name`` and ``status`` by default; ``tag`` when asked for). A task's sample is its
``tag``, or the text in brackets after the process name (``FASTQC (sample_1)``), which is how
nf-core pipelines name tasks. A task retried counts once, by its last attempt.
Docs: https://www.nextflow.io/docs/latest/reports.html
"""

from __future__ import annotations

import re

from hpcnav.readers import Group, Reading, table

DONE = {"COMPLETED", "CACHED"}
FAILED = {"FAILED", "ABORTED"}
_TAG = re.compile(r"\(([^()]*)\)\s*$")


class NextflowTrace:
    plugin_api = 1
    name = "nextflow_trace"

    def read(self, text: str) -> Reading | None:
        head, rows = table(text)
        if "name" not in head or "status" not in head:
            return None
        name_at, status_at = head.index("name"), head.index("status")
        tag_at = head.index("tag") if "tag" in head else None
        last: dict[str, tuple[str, str]] = {}  # task -> (sample, status), the last attempt wins
        for row in rows:
            task = row[name_at].strip()
            if not task:
                continue
            tag = row[tag_at].strip() if tag_at is not None else ""
            if not tag or tag == "-":
                m = _TAG.search(task)
                tag = m.group(1).strip() if m else ""
            last[task] = (tag, row[status_at].strip().upper())
        if not last:
            return None
        per: dict[str, list[int]] = {}
        for sample, status in last.values():
            if not sample:
                continue
            counts = per.setdefault(sample, [0, 0])
            counts[0] += status in DONE
            counts[1] += status in FAILED
        return Reading(
            done=sum(s in DONE for _, s in last.values()),
            failed=sum(s in FAILED for _, s in last.values()),
            unit="tasks",
            groups=[Group(name, done, failed) for name, (done, failed) in sorted(per.items())],
        )


READER = NextflowTrace()

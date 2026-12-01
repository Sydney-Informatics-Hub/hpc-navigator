"""The ``none`` adapter: the floor for a site with no adapter (§5A.10).

Every capability is off. The site still gets everything that comes from the job's own event
files (protected jobs, progress, checkpoints, GPU verdicts, guard alerts), but no queue state and
no commands that act.
"""

from __future__ import annotations

from typing import ClassVar

from hpcnav.adapters.base import BaseAdapter, Capabilities


class NoneAdapter(BaseAdapter):
    family: ClassVar[str] = "none"
    default_capabilities: ClassVar[Capabilities] = Capabilities()

    def version(self) -> str:
        return "none"

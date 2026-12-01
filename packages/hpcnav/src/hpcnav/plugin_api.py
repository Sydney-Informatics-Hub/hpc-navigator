"""What a local plugin may use from HPC Navigator (WP2.7, part 3): the API version it must
declare, and the shape of what it is handed. Everything else in ``hpcnav`` is out of bounds
for a plugin (``hpcnav.localplugins`` refuses the import).

A plugin is ``~/.hpcnav/plugins/<name>.py``::

    \"\"\"Busiest jobs this week, by GPU-hours.\"\"\"
    plugin_api = 1

    def busiest(ctx, args):
        jobs = sorted(ctx.jobs(everything=True), key=lambda j: j["gpu_hours"] or 0)
        return {"busiest": [j["name"] for j in jobs[-3:]]}

    def register(r):
        r.read_command("busiest", busiest, "The three jobs with the most GPU-hours")

It runs as ``hpcnav local busiest`` once ``hpcnav plugins enable busiest_jobs`` is approved.
A command gets a context with ``site`` (name, display name), ``jobs()``, ``job(name)`` and
``logs(name, tail)``, all plain copies, and returns a dict or a string. ``r.extension_key``
adds a job setting, written as literals, under the same rules as an ``extension_key`` data
addition.
"""

from hpcnav.plugins import PLUGIN_API

__all__ = ["PLUGIN_API"]

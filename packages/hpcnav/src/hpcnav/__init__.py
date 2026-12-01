"""HPC Navigator: what a researcher's jobs, agents and data are doing on a GPU cluster.

Core code (everything here except ``adapters/``, which holds only the interface in
``adapters/base.py`` for core to use) knows no scheduler by name: adapters are loaded by name
through entry points.
"""

__version__ = "0.1.0"

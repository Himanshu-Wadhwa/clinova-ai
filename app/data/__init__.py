"""Data layer: lazy engine, schema models, fixture loading, live adapters.

Nothing in this package opens a database connection at import time. That is a
hard requirement of the offline CI guarantee: importing ``app`` must be safe on
a machine with no Postgres running.
"""

from __future__ import annotations

__all__: list[str] = []

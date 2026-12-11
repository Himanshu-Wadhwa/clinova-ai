"""Clinova AI - Clinical Research & Drug Intelligence Agent.

Phase 0 package root. Everything importable here runs offline against bundled
fixtures; no live clinical API or model provider is contacted by any Phase 0
code path.
"""

from __future__ import annotations

__version__ = "0.1.0"

PHASE = 0

__all__ = ["PHASE", "__version__"]

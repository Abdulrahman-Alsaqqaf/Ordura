"""
ORDURA Pure AI, Intelligence & Synthetic Data Package (`WS-4`).

Architectural Boundaries (`ORDURA_Integrated_Development_Roadmap_v1.0.md §4 & §8.1`):
- 100% isolated from `intake_service`, `workers/*`, `order_management_service`,
  `FastAPI`, and `SQLAlchemy` runtime engines.
- Zero bare `assert` statements (`python -O` / `F-16` safe).
"""

from __future__ import annotations

__all__ = ["synthetic"]

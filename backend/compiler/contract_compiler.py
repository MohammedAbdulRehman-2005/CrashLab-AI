"""Deterministic Financial Contract Compiler facade: conflict detection & schema metadata.

Re-exports all public symbols from `backend.compiler.conflict_detector`.
"""

from __future__ import annotations

from backend.compiler.conflict_detector import (
    build_compiled_rule_schema,
    detect_conflicting_clauses,
)

__all__ = [
    "build_compiled_rule_schema",
    "detect_conflicting_clauses",
]

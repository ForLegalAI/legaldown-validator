"""Validation of LegalDown documents (§16, §T10)."""
from __future__ import annotations

from ..specification import SPEC_VERSION
from .core import FragmentKind, is_template, validate
from .result import (
    Blank,
    Diagnostic,
    DocumentIndex,
    InlineValues,
    PlacedMarker,
    SectionIndexEntry,
    ValidationResult,
)
from .rules import RULES

__all__ = [
    "RULES",
    "SPEC_VERSION",
    "Blank",
    "Diagnostic",
    "DocumentIndex",
    "FragmentKind",
    "InlineValues",
    "PlacedMarker",
    "SectionIndexEntry",
    "ValidationResult",
    "is_template",
    "validate",
]

"""legaldown.grammar — The language's constants and rules that need no document.

The vocabulary the specification fixes: directive names and parameters
(§11), placeholder, duration and question types (§10, §T2), the identifier format (§5.2),
currencies, file extensions (§2.1), the rule ids (§16, §T10), and the limits the parser
applies; and the small rules over them: the automatic identifier of a text (§5.3), the value
formats of §10, and template conditions (§T3).

This module is part of the supported API and covered by semantic versioning.
Every name here is the validator's own object, not a copy: the validator and
a tool built on this module cannot disagree about the language. Import them
from here; the modules they are defined in are internal and may be
reorganised.

    from legaldown.grammar import duration_problem, is_valid_iso_date

    is_valid_iso_date("2026-02-30")  # False
    duration_problem("30 D")         # "duration-invalid-unit"
"""
from __future__ import annotations

from .definitions import DELIMITER_PAIRS
from .directives import DIRECTIVE_PARAMS, KNOWN_DIRECTIVES, PLACEHOLDER_TYPE_PARAMS
from .identifiers import IDENTIFIER_RE, generate_identifier, is_identifier, slugify_identifier
from .languages import ISO_639_1_CODES
from .models import LIST_KINDS, PARAGRAPH_KINDS
from .parser import MAX_LIST_DEPTH, MAX_QUOTE_DEPTH
from .specification import SPEC_VERSION
from .validator.access import LEGALDOWN_SUFFIXES, is_legaldown
from .validator.conditions import (
    ALWAYS,
    DECISION_TYPES,
    VALUE_TYPES,
    Condition,
    Presence,
    Questions,
    parse_condition,
)
from .validator.rules import RENDERER_RULES, RULES
from .values import (
    DURATION_UNITS,
    KNOWN_CURRENCIES,
    VALID_DURATION_UNITS,
    duration_problem,
    is_amount_ambiguous,
    is_number,
    is_valid_iso_date,
    money_problem,
    text_problem,
)

__all__ = [
    # The specification
    "SPEC_VERSION",
    "LEGALDOWN_SUFFIXES",
    "is_legaldown",
    "RULES",
    "RENDERER_RULES",
    # Directives (§11)
    "KNOWN_DIRECTIVES",
    "DIRECTIVE_PARAMS",
    "PLACEHOLDER_TYPE_PARAMS",
    # Values (§3, §7.2, §10)
    "VALUE_TYPES",
    "DECISION_TYPES",
    "DURATION_UNITS",
    "VALID_DURATION_UNITS",
    "KNOWN_CURRENCIES",
    "ISO_639_1_CODES",
    "DELIMITER_PAIRS",
    # Structure and limits
    "LIST_KINDS",
    "PARAGRAPH_KINDS",
    "MAX_QUOTE_DEPTH",
    "MAX_LIST_DEPTH",
    # Identifiers (§5.2, §5.3)
    "IDENTIFIER_RE",
    "is_identifier",
    "slugify_identifier",
    "generate_identifier",
    # The forms of values (§10, §T7.1)
    "is_number",
    "is_valid_iso_date",
    "money_problem",
    "is_amount_ambiguous",
    "duration_problem",
    "text_problem",
    # Conditions (§T3, §T4)
    "parse_condition",
    "Condition",
    "Questions",
    "Presence",
    "ALWAYS",
]

"""Anchor and condition markers (spec §5.2, §5.7, §T3).

A marker ends a heading, a list item's first paragraph or a top-level
paragraph; only comments may follow it::

    marker    ::= "{" attribute ( ws+ attribute )* "}"
    attribute ::= "#" identifier | "when=" condition
    condition ::= [ "!" ] identifier [ ":" identifier ]

``read_markers`` finds the marker that ends a scanned text and all other text
that looks like marker syntax; whether a marker may stand where it is, is for
the caller to say. Shared by the parser, the validator and assembly.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass

from .inline import IN_COMMENT, Inline, scan

_ID = r"[a-z][a-z0-9-]*"
IDENTIFIER_RE = re.compile(_ID)
_CONDITION = rf"!?{_ID}(?::{_ID})?"
_ATTRIBUTE_RE = re.compile(rf"#(?P<id>{_ID})|when=(?P<when>{_CONDITION})")
#: Text that holds ``when=`` for the rule condition-invalid (§T3), mistyped forms included.
WHEN_RE = re.compile(r"\bwhen\s*[=:]", re.IGNORECASE)
_ENDING_RE = re.compile(r"\{(?:#[^{}]*|when=[^{}]*)\}\Z")


@dataclass(frozen=True, slots=True)
class Marker:
    """A marker's attributes, as written: ``identifier`` for ``#id`` and
    ``condition`` for ``when=``, each ``""`` when absent. The identifier may be
    badly formed (``{#Late Fees}``): the marker then gives none (anchor-format, §5.2)."""

    identifier: str = ""
    condition: str = ""

    @property
    def well_formed(self) -> bool:
        return not self.identifier or IDENTIFIER_RE.fullmatch(self.identifier) is not None


@dataclass(frozen=True, slots=True)
class Markers:
    """The marker syntax of a text (``read_markers``), by offsets in it."""

    #: The marker that ends the text and where it lies, or None.
    marker: Marker | None = None
    span: tuple[int, int] = (0, 0)
    #: Marker syntax that is only literal text (§5.7, §T3): where each begins and
    #: ends, and whether it holds ``when=``.
    literal: tuple[tuple[int, int, bool], ...] = ()


def _written(marker: str) -> str:
    """*marker*, whose comments are ``IN_COMMENT``, without them: one before the closing brace is no
    text of the marker, unlike a space there."""
    inner = marker[:-1]
    kept = inner.rstrip(" \t" + IN_COMMENT)
    return (kept + "}" if IN_COMMENT in inner[len(kept):] else marker).replace(IN_COMMENT, " ")


def parse_marker(text: str) -> Marker | None:
    """The marker *text* (braces included) holds, or None when it is not one:
    an attribute other than ``#id`` and ``when=``, one written twice, or a badly
    formed condition. A badly formed identifier alone is still a marker (§5.2)."""
    if not (text.startswith("{") and text.endswith("}")):
        return None
    inner = text[1:-1]
    identifier = condition = ""
    for word in re.split(r"[ \t]+", inner):
        attribute = _ATTRIBUTE_RE.fullmatch(word)
        if attribute is None or (identifier if attribute["id"] else condition):
            break
        if attribute["id"]:
            identifier = attribute["id"]
        else:
            condition = attribute["when"]
    else:
        return Marker(identifier, condition)
    if inner.startswith("#") and "{" not in inner and inner.count("#") == 1 and not WHEN_RE.search(inner):
        return Marker(inner[1:])
    return None


def read_markers(found: Inline) -> Markers:
    """The markers of a scanned text: the one that ends it, comments after it
    left out, and any other marker syntax. One that follows other marker syntax
    directly, or that has no text before it, is literal text (§T3)."""
    view = found.view
    if "{" not in view:
        return Markers()
    ordinary = view.replace(IN_COMMENT, " ")
    text = ordinary.rstrip(" \t\n")
    marker, span = None, (0, 0)
    ending = _ENDING_RE.search(text, max(text.rfind("{"), 0))
    if ending is not None:
        before = text[:ending.start()].rstrip(" \t\n")
        if before and not _ENDING_RE.search(before, max(before.rfind("{"), 0)):
            marker = parse_marker(_written(view[slice(*ending.span())]))
            if marker is not None:
                span = ending.span()
    literal = []
    pos = 0
    limit = span[0] if marker is not None else len(ordinary)
    whens = [match.start() for match in WHEN_RE.finditer(ordinary, 0, limit)]
    opening = "{" if whens else "{#"
    end = 0  # of the text that the last brace began: the next has the same up to there
    while (start := ordinary.find(opening, pos, limit)) >= 0:
        if start >= end:
            close = ordinary.find("}", start, limit)
            end = limit if close < 0 else close + 1
        holds_when = bisect_left(whens, start) < bisect_left(whens, end)
        if holds_when or close >= 0 and ordinary.startswith("{#", start):
            literal.append((start, end, holds_when))
            pos = end
        elif close < 0:
            break  # nor does any brace after it
        else:
            pos = start + 1
    return Markers(marker, span, tuple(literal))


def without_marker(text: str, span: tuple[int, int]) -> str:
    """*text* without its marker at *span* and the space before it; comments
    after the marker stay."""
    before, after = text[:span[0]].rstrip(" \t\n"), text[span[1]:].strip(" \t\n")
    return f"{before} {after}" if after else before


def split_heading(text: str) -> tuple[str, Marker]:
    """A heading's text without its marker, and the marker (empty when there
    is none). Comments after the marker stay in the text, before it."""
    if "{" in text:
        found = read_markers(scan(text))
        if found.marker is not None:
            return without_marker(text, found.span), found.marker
    return text.strip(" \t"), Marker()


def format_marker(marker: Marker) -> str:
    """The source of *marker*, ``#id`` first (§T3); ``""`` when empty."""
    attributes = [f"#{marker.identifier}"] if marker.identifier else []
    if marker.condition:
        attributes.append(f"when={marker.condition}")
    return "{" + " ".join(attributes) + "}" if attributes else ""

"""LegalDown defined-term handling (spec section 7).

A definition is declared by writing the term in quotation marks followed
immediately by a ``{{def: id}}`` anchor (``"Services" {{def: services}}``). The
quotation marks are a *source-only* delimiter -- never rendered -- and the
``{{def:}}`` directive emits no visible output of its own; it anchors the
preceding term and registers the id. Definitions may appear anywhere: at the
top of a Definitions section, or inline at first use.

This module is the single source of truth for recognising definition anchors.
It is reused by the parser, serializer, validator, HTML/DOCX renderers, clause
analysis, and the editor glossary.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from itertools import accumulate
from typing import NamedTuple

from .directives import Directive
from .identifiers import IDENTIFIER_RE, generate_identifier
from .inline import Inline, decode, emphasis, is_word_space, scan, strip_space
from .markdown import FENCE_OPEN_RE, DraftingNotes, is_indented_code
from .models import LIST_KINDS, Block, Document, list_items

#: The quotation marks that delimit a defined term (§7.2), as (opening, closing)
#: pairs. The set is fixed, whatever the document's language.
DELIMITER_PAIRS: tuple[tuple[str, str], ...] = (
    ('"', '"'), ("“", "”"), ("„", "”"), ("”", "”"), ("„", "“"), ("«", "»"), ("»", "«"),
)
_OPENING: dict[str, str] = {}
for _open, _close in DELIMITER_PAIRS:
    _OPENING[_close] = _OPENING.get(_close, "") + _open
#: The double marks an odd number of which inside a term shows nested or mixed marks.
DOUBLE_MARKS = "\"“”„«»"
SINGLE_MARKS = "'‘’‚‹›"
#: What may stand directly before an opening ``"`` or ``”``, besides whitespace.
_BEFORE_OPENING = "([/-–—'’*_"


@dataclass(slots=True)
class DefinitionAnchor:
    """A ``{{def:}}`` directive and the quoted term it anchors (§7.2).

    ``term`` is the term as it would be printed, or ``None`` when no quoted span
    precedes the directive; *problem* then says why. ``start`` is the offset of the
    opening quotation mark, or of the directive when there is none, and *span* is
    where the text between the marks lies.
    """

    directive: Directive
    term: str | None
    start: int
    span: tuple[int, int] = (0, 0)
    #: True when emphasis stands inside or around the quotation marks (def-emphasis).
    emphasis: bool = False
    #: True when a blank or choice stands in the term (def-term-variable).
    variable: bool = False
    problem: str = ""

    @property
    def identifier(self) -> str:
        """The identifier the anchor declares, or ``""`` when it declares nothing:
        without a term, or with a blank in it and no written identifier."""
        if self.term is None or self.directive.malformed:
            return ""
        if self.directive.positional:
            return self.directive.positional
        return "" if self.variable else generate_identifier(self.term)[0]


def _printed(text: str, start: int, end: int, covered: list[tuple[int, int, str]]) -> str:
    """The text of ``[start, end)`` of a scanned text as it would be printed:
    without comments and emphasis markers, a code span or link by its text,
    escapes and character references decoded. *covered* is ``_covered`` of it."""
    out: list[str] = []
    pos = start
    for at, stop, kind in covered[bisect_left(covered, (start, 0, "")):bisect_left(covered, (end, 0, ""))]:
        if at < pos:
            continue
        out.append(decode(text[pos:at]))
        if kind == "code":
            ticks = len(text[at:stop]) - len(text[at:stop].lstrip("`"))
            content = text[at + ticks:stop - ticks].replace("\n", " ")
            out.append(content[1:-1] if content.startswith(" ") and content.endswith(" ") and content.strip() else content)
        elif kind == "autolink":
            out.append(text[at + 1:stop - 1])
        elif kind in ("html", "directive"):
            out.append(text[at:stop])
        pos = stop
    out.append(decode(text[pos:end]))
    return "".join(out)


def _covered(found: Inline, marks: set[int]) -> list[tuple[int, int, str]]:
    """What is not printed as it is written, or at all, in order: ``(start, end, kind)``."""
    covered = [(at, stop, kind) for kind, at, stop in found.literals]
    covered += [(d.start, d.end, "directive") for d in found.directives]
    covered += [(at, at + 1, "mark") for at in marks]
    for link in found.links:
        if link.kind in ("link", "image"):
            covered += [(link.start, link.text[0], "mark"), (link.text[1], link.text[1] + 1, "mark")]
    return sorted(covered)


def find_definition_anchors(text: str, *, found: Inline | None = None) -> list[DefinitionAnchor]:
    """Every ``{{def:}}`` in *text*, that of one paragraph or table cell, each
    with the quoted term before it (§7.2). A malformed one is not among them: it
    declares nothing (§11.4). *found* is ``scan(text)`` when the caller has it."""
    found = found or scan(text)
    definitions = [d for d in found.directives if d.name == "def" and not d.malformed]
    if not definitions:
        return []
    view = found.view
    spans = emphasis(found)
    marks = {at for start, end, width in spans for at in (*range(start, start + width), *range(end - width, end))}
    # Where each emphasis that begins before a place ends at the latest, and where the insertions are.
    starts = sorted((start, stop) for start, stop, _width in spans)
    ends = list(accumulate((stop for _start, stop in starts), max))
    insertions = [d.start for d in found.directives if d.name in ("placeholder", "choose") and not d.malformed]

    def emphasized(opening: int, end: int) -> bool:
        at = bisect_left(starts, (opening, 0))
        return at > 0 and ends[at - 1] > end - 1

    def varies(opening: int, end: int) -> bool:
        at = bisect_right(insertions, opening)
        return at < len(insertions) and insertions[at] < end

    covered = _covered(found, marks)
    return [_anchor(directive, text, view, covered, marks, emphasized, varies) for directive in definitions]


def _anchor(
    directive: Directive, text: str, view: str, covered: list[tuple[int, int, str]], marks: set[int],
    emphasized: Callable[[int, int], bool], varies: Callable[[int, int], bool],
) -> DefinitionAnchor:
    def none(problem: str) -> DefinitionAnchor:
        return DefinitionAnchor(directive, None, directive.start, problem=problem)

    line = view.rfind("\n", 0, directive.start) + 1
    end = directive.start
    while end > line and view[end - 1] in " \t":
        end -= 1
    around = False
    while end > line and end - 1 in marks:
        end -= 1
        around = True
    closing = view[end - 1] if end > line else ""
    openings = _OPENING.get(closing, "")
    if not openings:
        if closing and closing in SINGLE_MARKS:
            return none("single quotation marks do not define a term: write double ones")
        return none("no quoted term stands directly before it on the same line")
    opening = max(view.rfind(mark, line, end - 1) for mark in openings)
    if opening < 0:
        return none(f"no opening mark stands before the closing {closing} on the same line")
    inside = view[opening + 1:end - 1]
    if not strip_space(inside):
        return none("nothing stands between the quotation marks")
    before = text[opening - 1] if opening else ""
    if view[opening] in "\"”" and before and not is_word_space(before) and before not in _BEFORE_OPENING:
        return none(f"the opening mark directly follows '{before}': quotation marks are probably nested or mixed")
    if sum(inside.count(mark) for mark in DOUBLE_MARKS) % 2:
        return none("the term holds an odd number of double quotation marks: they are probably nested or mixed")
    span = (opening + 1, end - 1)
    return DefinitionAnchor(
        directive=directive,
        term=strip_space(_printed(text, *span, covered)),
        start=opening,
        span=span,
        emphasis=around or any(at in marks for at in range(*span)) or opening - 1 in marks
        or emphasized(opening, end),
        variable=varies(opening, end),
    )


# ---------------------------------------------------------------------------
# Definition collection
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DefinitionRef:
    """A single declared definition with its source location (none in a drafting note, §T6)."""

    id: str
    term: str
    section_index: int | None  # index in document.sections; None for the preamble (§4.4)
    block_index: int
    #: Index of the text it is in, in block_fragments(block); None for the
    #: term and id a definition block holds in its own fields.
    fragment_index: int | None
    inline: bool       # True: mid-text anchor; False: leading anchor of a definition block
    auto_id: bool      # True if the id was derived from the term (omitted in source)
    #: True if deriving the id dropped letters or digits without an ASCII
    #: form (§5.3): an explicit id is recommended (def-lossy-slug).
    lossy_id: bool = False
    #: The ``{{def:}}``'s offset in its text, for an inline anchor.
    offset: int = 0


class Fragment(NamedTuple):
    """A text of a block that may hold directives and markers
    (``block_fragments``): the *text*, and whether its end is an anchor
    position (§5.7)."""

    text: str
    anchor: bool


class ListFragment(NamedTuple):
    """A ``Fragment`` of a list (``list_fragments``), with the *items* it is
    in: each item's number, outermost first."""

    text: str
    anchor: bool
    items: tuple[int, ...]


def block_fragments(block: Block) -> list[Fragment]:
    """The free-text fragments of *block* that may contain inline directives,
    each with whether a ``{#id}`` at its very end is in an anchor position.

    Anchor positions (§5.7) are the end of a top-level paragraph (including
    one the parser split around a lifted {{ref:}} or {{term:}}) and the end
    of a list item's first paragraph; a block quote or a table cell never is
    one. A list's fragments are its items' blocks', in order
    (``list_fragments``); a block quote's, those of the blocks it holds
    (each read as its own text), so that nothing written in one block — a
    code span or comment left open — runs into the next, and code and raw
    HTML in it hold none (§11.4).
    """
    return [Fragment(text, position) for text, position, _items, _scope in _fragments(block)]


def list_fragments(block: Block) -> list[ListFragment]:
    """The fragments of a list's items, as ``block_fragments`` lists them:
    each with whether its end is an anchor position — the end of an item's
    first paragraph, the block it opens with (§5.7) — and the items it is
    in, outermost first. Items are numbered in pre-order among all the
    list's items: an item before the items nested in it, empty items
    included (§T3). A list in a block quote is no unit: its fragments are
    in the items the quote is in."""
    return [ListFragment(text, position, items) for text, position, items, _scope in _fragments(block)]




def _fragments(
    block: Block, quotes: list[tuple[str, range]] | None = None, definitions: list[int] | None = None
) -> list[tuple[str, bool, tuple[int, ...], int]]:
    """``list_fragments`` of any block, each with its scope
    (``fragment_scopes``): the one walk that numbers fragments, items and
    scopes, and finds the quotes (``quote_ranges``) when *quotes* is given, and,
    when *definitions* is, how many fragments come before each link reference
    definition (#92), in the order of the definitions."""
    from .parser import MAX_QUOTE_DEPTH, quote_content  # the parser builds on this module

    fragments: list[tuple[str, bool, tuple[int, ...], int]] = []
    count = 0
    scope = 0  # the next scope number

    def walk(block: Block, depth: int, path: tuple[int, ...], anchor: bool, units: bool, held: int = 0) -> None:
        # *depth*: the items and quotes *block* is in, *held*: the quotes (#139); *anchor*: whether its
        # end may be an anchor position; *units*: whether its items are
        # units, numbered — not in a quote.
        nonlocal count, scope
        if block.kind in LIST_KINDS:
            for item in list_items(block):
                inner = path
                if units:
                    inner = (*path, count)
                    count += 1
                k = 0  # the blocks before child that are text: a link reference definition is none (§4.7, #92)
                for child in item.blocks:
                    # A nested list's items' first paragraphs are anchor
                    # positions as its own are; of the item's other blocks,
                    # the first paragraph it opens with.
                    first = child.kind in LIST_KINDS or (k == 0 and child.kind == "paragraph")
                    walk(child, depth + 1, inner, anchor and first, units, held)
                    k += child.kind != "link_definition"
        elif block.kind == "quote":
            at, slot = len(fragments), len(quotes) if quotes is not None else 0
            if quotes is not None:
                quotes.append((block.text.split("\n", 1)[0].strip(), range(0)))
            if held < MAX_QUOTE_DEPTH:
                children, _spans = quote_content(block.text, depth + 1)
                for child in children:
                    walk(child, depth + 1, path, False, False, held + 1)
            elif block.text:
                # Too deep to read: its text as one, its fenced code blanked.
                fragments.append((block.text, False, path, scope))
                scope += 1
            if quotes is not None:
                quotes[slot] = (quotes[slot][0], range(at, len(fragments)))
        else:
            if definitions is not None and block.kind == "link_definition":
                definitions.append(len(fragments))
            own = _scoped_fragments(block)
            fragments.extend((text, position and anchor, path, scope + number) for text, position, number in own)
            if own:
                scope += max(number for _text, _position, number in own) + 1

    walk(block, 0, (), True, True)
    return fragments




def fragments_before_target(block: Block) -> int:
    """For a block the parser lifted a ``{{ref:}}`` or ``{{term:}}`` from: how many of its
    ``block_fragments`` come before the target, so that it is read between that many and the
    rest: its text and the text before it, as ``_scoped_fragments`` lists them."""
    return _fragments_and_target(block)[1]


def _scoped_fragments(block: Block) -> list[tuple[str, bool, int]]:
    """``_own_fragments``, each with its scope within the block
    (``fragment_scopes``): 0 for the text, prefix and suffix, 1 for the
    header row of a table and 2 on for its rows."""
    return _fragments_and_target(block)[0]


def _fragments_and_target(block: Block) -> tuple[list[tuple[str, bool, int]], int]:
    """``_scoped_fragments``, and where a lifted target sits among them: how many come before it
    (the text, then the text before the target; the text after it is the rest)."""
    if block.kind in ("html", "source", "link_definition") or (
        block.kind == "code" and (
            is_indented_code(block.text)
            or ("\n" not in block.text and FENCE_OPEN_RE.match(block.text))
        )
    ):
        # Raw HTML and indented code: no directive or marker is recognized
        # (§11.4). A source block is not read at all: its text is read once
        # written and parsed (``serialize``). Nor is a link reference
        # definition, which holds no text: the parser leaves a definition
        # with a directive in it a paragraph (#92), so there is none to read
        # in a block, and a model built in code is written as it is. A fenced block's text
        # is read with its fence blanked (below): text a model puts after its
        # closing fence is checked -- which needs
        # at least the fence's own line and one more, so a fence with nothing
        # after it (unclosed at EOF, one line) is code through and through.
        return [], 0
    paragraph = block.kind in ("paragraph", "definition")
    lifted = block.kind in ("ref", "term")
    fragments: list[tuple[str, bool, int]] = []
    if block.kind == "code" and block.text:
        return [], 0
    elif block.text:
        fragments.append((block.text, paragraph, 0))
    if block.prefix:
        fragments.append((block.prefix, False, 0))
    before = len(fragments)
    if block.suffix:
        fragments.append((block.suffix, lifted, 0))
    fragments.extend((cell, False, 1) for cell in block.headers if cell)
    fragments.extend((cell, False, 2 + number) for number, row in enumerate(block.rows) for cell in row if cell)
    return fragments, before


def text_fragments(block: Block) -> list[str]:
    """All free-text fragments of a block that may contain inline directives."""
    return [fragment for fragment, _anchor_position in block_fragments(block)]


def collect_definitions(document: Document) -> list[DefinitionRef]:
    """Collect every definition declared in *document*, in document order.

    Scans both ``definition`` blocks (a paragraph whose leading token is a
    definition anchor) and inline anchors inside any text fragment. A
    ``{{def:}}`` in a drafting note is left out: assembly removes the note, and
    ``drafting-note-invalid`` reports it (§T6). So is one that declares nothing (§7.2).
    """
    refs: list[DefinitionRef] = []
    for section_index, block_index, block in document.iter_indexed_blocks():
        quotes: list[tuple[str, range]] = []
        notes: DraftingNotes | None = None  # the block's drafting notes, once a definition asks (§T6)
        if block.kind == "definition":
            term = (block.term or "").strip()
            raw_id = (block.definition_id or "").strip()
            did, lossy = (raw_id, False) if raw_id else generate_identifier(term)
            refs.append(
                DefinitionRef(
                    id=did,
                    term=term or id_term(did),
                    section_index=section_index,
                    block_index=block_index,
                    fragment_index=None,
                    inline=False,
                    auto_id=not raw_id,
                    lossy_id=lossy,
                )
            )
        # (the one walk that numbers the fragments and finds the quotes among them)
        for fragment_index, (fragment, *_rest) in enumerate(_fragments(block, quotes)):
            if "{{def:" not in fragment:
                continue
            for anchor in find_definition_anchors(fragment):
                did = anchor.identifier
                if anchor.term is None or not did:
                    continue
                if notes is None:
                    notes = DraftingNotes(quotes)
                if fragment_index in notes:
                    continue
                auto = not anchor.directive.positional
                refs.append(
                    DefinitionRef(
                        id=did,
                        term=anchor.term,
                        section_index=section_index,
                        block_index=block_index,
                        fragment_index=fragment_index,
                        inline=True,
                        auto_id=auto,
                        lossy_id=auto and generate_identifier(anchor.term)[1],
                        offset=anchor.directive.start,
                    )
                )
    return refs


def id_term(def_id: str) -> str:
    """The term a definition written with an empty one reads as: its id,
    hyphens as spaces, each word capitalized (``"" {{def: late-fee}}`` is
    "Late Fee")."""
    return def_id.replace("-", " ").title()


def definition_lookup(refs: list[DefinitionRef]) -> dict[str, str]:
    """Build an ``{id: term}`` lookup from definition refs (first wins), as
    ``validate`` builds its ``index.definition_lookup``: an empty term
    reads as its id (``id_term``), and an id that is not a valid identifier
    (anchor-format) is not registered."""
    lookup: dict[str, str] = {}
    for ref in refs:
        if IDENTIFIER_RE.fullmatch(ref.id):
            lookup.setdefault(ref.id, ref.term or id_term(ref.id))
    return lookup

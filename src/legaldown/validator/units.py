"""The structural units of a document and their presence conditions
(spec §5.7, §12.2, §15.3).

Sections, list items, top-level and preamble paragraphs, and include
paragraphs are the units a condition may attach to. This module finds every
marker in the body, decides whether it is in a marker position, and gives
each unit its *presence*: its own condition together with those of the
sections and list items enclosing it.
"""
from __future__ import annotations

import posixpath
import re
from bisect import bisect_right
from collections.abc import Callable, Container, Iterator
from dataclasses import dataclass, field
from itertools import accumulate
from typing import Any

from ..directives import Directive, Lexed, is_escaped, lex
from ..markdown import comment_closers, comment_end, find_all, strip_comments
from ..markers import MARKER_RE, Marker, is_look_alike, parse_marker
from ..models import LIST_KINDS, PARAGRAPH_KINDS, Block, Document
from ..positions import Locator
from .conditions import ALWAYS, Condition, Presence, condition_problem, parse_condition
from .patterns import MAX_SECTION_LEVEL


def is_include_only(text: str, directives: list[Directive]) -> bool:
    """True if *text* holds a single ``{{include:}}`` directive and nothing
    else but comments, which are not rendered (§8.6). *directives* are lexed
    from a string that begins with *text*."""
    inside = [d for d in directives if d.end <= len(text)]
    return (
        len(inside) == 1
        and inside[0].name == "include"
        and not inside[0].malformed
        and not strip_comments(text[: inside[0].start]).strip()
        and not strip_comments(text[inside[0].end:]).strip()
    )


@dataclass(frozen=True, slots=True)
class FoundMarker:
    """A marker, or a look-alike, found in body text."""

    source: str  # as written
    marker: Marker | None  # None when it is not a marker (§15.3)
    section: int | None  # the section's index, or None in the preamble
    block: int
    fragment: int  # the index of its text in block_fragments(block)
    #: Why it is literal text (anchor-misplaced), or "" when it is in a
    #: marker position.
    misplaced: str
    #: True for the marker of a paragraph holding only an {{include:}}: its
    #: #id is ignored (§12.2), its condition applies.
    include_only: bool
    #: True for a preamble paragraph's condition, which only a template
    #: places (§5.7).
    template_only: bool
    #: Its offset in its text.
    offset: int = 0
    #: Where it is written in the source the document was parsed from (#150): ``(start, end)``, offsets
    #: in the text given to ``parse`` (for ``load``, the file's text, a byte-order mark included), in code
    #: points, *end* exclusive: ``source[start:end]`` is the marker as written, which is ``self.source``
    #: but for a comment or code span in it, which ``self.source`` blanks, and a ``|`` in a table cell,
    #: written ``\|``. None when the document has no ``layout()``: it was built in code, or changed since
    #: it was parsed (as ``layout()``, an edit that keeps every text's length is not told apart); and when
    #: its block's source does not hold it as its text does (``Locator.marker_span``). Not compared: it
    #: says where the marker is, not what it is.
    span: tuple[int, int] | None = field(default=None, compare=False)
    #: The file line, counted from 1, that it is written on, as ``SourceLayout`` counts lines; None
    #: with no span.
    line: int | None = field(default=None, compare=False)

    def placed(self, template: bool) -> bool:
        """True if the marker is in a marker position: its #id and condition
        apply. A preamble paragraph's condition is placed only in a
        template (§5.7)."""
        return not self.misplaced or (self.template_only and template)


_ANYWHERE = (
    "not in a marker position and is literal text: markers go after a heading's "
    "text, or at the end of a list item's first paragraph or of a paragraph directly "
    "inside a section (§5.7, §15.3)"
)
_NOT_A_MARKER = (
    "not a marker and is literal text: a marker holds '#id', 'when=condition', or "
    "both, each at most once (§15.3)"
)
_PREAMBLE_CONDITION = (
    "a condition on a preamble paragraph, which applies only in a template (§5.7, "
    "§15.3); in this document it is literal text"
)
_PREAMBLE_ITEM = (
    "in the preamble, where only a paragraph may carry a condition (§5.7, §15.3); "
    "on a list item it is literal text"
)
_PREAMBLE_ANCHOR = (
    "in the preamble, which carries no anchors (§4.4); it is literal text. A "
    "preamble paragraph in a template may carry a condition alone (§15.3)"
)


def marker_matches(text: str, lexed: Lexed) -> Iterator[re.Match[str]]:
    """The markers and look-alikes in *text*, whose lexing is *lexed*: not
    in code or comments (blanked in the lexer's view), not escaped, and not
    in a directive's value (§11.4)."""
    # Whether an offset is in a directive is a bisect, not a pass over them
    # all: a paragraph of many markers and directives would be quadratic
    # (#94). ``reach[i]`` is how far the first ``i + 1`` directives reach,
    # so overlapping ones, which a custom lexer may give, count as well.
    spans = sorted((d.start, d.end) for d in lexed.directives if not d.malformed)
    starts = [start for start, _end in spans]
    reach = list(accumulate((end for _start, end in spans), max))
    for match in MARKER_RE.finditer(lexed.view):
        if not is_look_alike(match.group(0)):
            continue
        at = bisect_right(starts, match.start())  # the directives starting at or before it
        if not is_escaped(text, match.start()) and not (at and reach[at - 1] > match.start()):
            yield match


_NOT_SPACE_RE = re.compile(r"\S")


def blank_from(text: str) -> Callable[[int], bool]:
    """A test of whether *text* from an offset on holds nothing but
    whitespace and comments, which are not rendered (§8.6): the offset is
    in marker position when it does. Each answer equals
    ``not strip_comments(text[offset:]).strip()``, but costs no scan of the
    rest of the text (#94).

    A comment opening at *p* — as ``HTML_COMMENT_RE`` would match on
    ``text[p:]`` — ends at some *e*, and the text from *p* on is blank when
    the text from *e* is. It is judged right to left, with the end of each
    comment found by a bisect among the ``-->`` of the text."""
    closers = comment_closers(text)
    openers = find_all(text, "<!--")

    blank_at: dict[int, bool] = {}  # an offset past a comment: the rest is blank
    blank_comment: dict[int, bool] = {}  # an opener: the rest after its comment is blank

    def rest_blank(offset: int) -> bool:
        if offset not in blank_at:
            found = _NOT_SPACE_RE.search(text, offset)
            blank_at[offset] = found is None or blank_comment.get(found.start(), False)
        return blank_at[offset]

    for opener in reversed(openers):
        end = comment_end(text, opener, closers)
        if end is not None:
            blank_comment[opener] = rest_blank(end)
    return rest_blank


def include_paragraph(text: str, lexed: Lexed) -> Directive | None:
    """The ``{{include:}}`` of a paragraph that holds only it and, at most, its
    marker (§12.2): *text* is the paragraph, *lexed* its lexing. Anything else
    — an include in a sentence or a list item, a second directive, text — is
    not an include paragraph and is not replaced by a fragment. A marker that
    is no marker (``{#id class=x}``) is text, as assembly reads it."""
    if "{{include" not in text:
        return None
    head = text
    if "{" in text and ("#" in text or "when=" in text):
        blank = blank_from(text)
        # Only the last marker can end the paragraph.
        last = None
        for match in marker_matches(text, lexed):
            if blank(match.end()):
                last = match
        if last is not None and parse_marker(last.group(0)) is not None:
            head = text[: last.start()]
    if not is_include_only(head, lexed.directives):
        return None
    return next(d for d in lexed.directives if d.name == "include" and d.end <= len(head))


def paragraph_include(block: Block, text: str, lexed: Lexed) -> Directive | None:
    """The ``{{include:}}`` of *block*, if it is an include paragraph (§12.2): a top-level
    paragraph (one in a quote, a list or a table is text) whose first text fragment,
    *text* (lexed as *lexed*), holds only it and, at most, its marker. The one place
    that says what an include paragraph is, for the body check and for the files a
    template refuses."""
    return include_paragraph(text, lexed) if block.kind == "paragraph" else None


def include_key(directive: Directive) -> str:
    """The key an ``{{include:}}`` is read by: its path, normalised (``posixpath.normpath``),
    or "" for one that names no file. The one place that says so, for assembly and the
    validator."""
    return posixpath.normpath(directive.positional) if directive.positional else ""


def block_include(block: Block, lex_fragment: Callable[[str], Lexed] = lex) -> Directive | None:
    """The ``{{include:}}`` of *block* if it is an include paragraph (``paragraph_include``),
    read from its first text fragment, which is what the validator and assembly both
    read. The text is lexed only if it can hold an include; a block with no text fragment
    (one built in code) holds none."""
    # Only to skip the lazy import and ``text_fragments`` for a block that cannot be one:
    # ``paragraph_include`` stays the rule.
    if block.kind != "paragraph":
        return None
    from ..definitions import text_fragments  # definitions -> validator.helpers -> validator: a cycle at import

    texts = text_fragments(block)
    if not texts or "{{include" not in texts[0]:
        return None
    return paragraph_include(block, texts[0], lex_fragment(texts[0]))


def iter_include_paragraphs(
    document: Document, lex_fragment: Callable[[str], Lexed] = lex
) -> Iterator[tuple[int | None, int, Directive]]:
    """The include paragraphs of *document*, in order, each as (section, block, directive):
    a light walk that lexes only the first text fragment of a paragraph that can hold one."""
    for section, index, block in document.iter_indexed_blocks():
        directive = block_include(block, lex_fragment)
        if directive is not None:
            yield section, index, directive


def find_markers(
    document: Document, lex_fragment: Callable[[str], Lexed] = lex, *, where: Locator | None = None,
    headed: Container[int] = (),
) -> list[FoundMarker]:
    """Every marker and look-alike in the document's body text, outside code,
    comments, directives, and escapes (§11.4), with its place: placed or not.
    ``FoundMarker.placed(template)`` says which of them apply.

    *lex_fragment* reads a text's directives; by default, the package lexer.
    *where*: a ``Locator`` of *document* the caller already has, to read the
    markers' ``span`` with; else one is built for the first marker.
    *headed*: the blocks before the first heading that are read as a section's, where a marker has its place all the
    same: those of a file that stands under a heading where it is used (``Instance.headed``).
    """
    # Imported here, as in core.py: definitions -> validator.helpers ->
    # validator/__init__ -> core -> units would otherwise be a cycle.
    from ..definitions import block_fragments

    found: list[FoundMarker] = []
    # Built for the first marker, when the caller gave none: most blocks hold none.
    for section, block_index, block in document.iter_indexed_blocks():
        preamble = section is None and block_index not in headed
        for fragment_index, (fragment, position) in enumerate(block_fragments(block)):
            if "{" not in fragment or ("#" not in fragment and "when=" not in fragment):
                continue
            lexed = lex_fragment(fragment)
            fragment_blank_from = None
            for m in marker_matches(fragment, lexed):
                marker = parse_marker(m.group(0))
                # Only whitespace and comments may follow a marker, to the
                # end of its paragraph: a comment is not rendered (§8.6),
                # but a code span is text.
                if position and fragment_blank_from is None:
                    fragment_blank_from = blank_from(fragment)
                at_end = position and fragment_blank_from(m.end())
                include_only = (
                    at_end
                    and block.kind == "paragraph"
                    and is_include_only(fragment[:m.start()], lexed.directives)
                )
                template_only = bool(
                    preamble
                    and at_end
                    and block.kind in PARAGRAPH_KINDS
                    and marker
                    and marker.condition
                    and not marker.identifier
                    and not include_only
                )
                if marker is None:
                    misplaced = _NOT_A_MARKER
                elif not at_end:
                    misplaced = _ANYWHERE
                elif preamble and marker.identifier and not include_only:
                    misplaced = _PREAMBLE_ANCHOR
                elif template_only:
                    misplaced = _PREAMBLE_CONDITION
                elif preamble and block.kind in LIST_KINDS and marker.condition:
                    misplaced = _PREAMBLE_ITEM
                elif preamble and not include_only:
                    misplaced = _ANYWHERE
                else:
                    misplaced = ""
                if where is None:
                    where = Locator(document)
                written = where.marker_span(section, block_index, fragment_index, m.start(), fragment[m.start():m.end()])
                found.append(
                    FoundMarker(
                        m.group(0), marker, section, block_index, fragment_index,
                        misplaced, include_only, template_only, m.start(),
                        None if written is None else written[:2],
                        None if written is None else written[2],
                    )
                )
    return found


def own_presence(text: str, questions: Any) -> Presence:
    """The presence a unit's own condition *text* adds: nothing when it has
    none, or when it is invalid (reported as condition-invalid), so reasoning
    never rests on a broken condition."""
    if not text or condition_problem(text, questions):
        return ALWAYS
    condition: Condition = parse_condition(text)  # valid: never None
    return frozenset({condition})


def opening_blocks(document: Document) -> range:
    """The blocks of *document* before its first heading, as ``find_markers`` takes them for *headed*."""
    return range(len(document.preamble))


class Units:
    """The presence of every unit in a document (§15.3).

    Built from the markers found in the body; *template* decides whether a
    preamble paragraph's condition applies (in any other document it is
    literal text, §5.7). Only valid conditions (no condition-invalid) enter a
    presence, so an error is reported once and reasoning stays sound.
    """

    def __init__(
        self,
        document: Document,
        markers: list[FoundMarker],
        questions: Any,
        *,
        template: bool,
    ) -> None:
        self._blocks = [document.preamble, *(s.blocks for s in document.sections)]
        self._section_presence: list[Presence] = []
        self._section_enclosing: list[Presence] = []
        stack: list[tuple[int, Presence]] = []  # (level, presence) of open sections
        for section in document.sections:
            level = min(max(section.level, 1), MAX_SECTION_LEVEL)  # clamped, as numbering does
            while stack and stack[-1][0] >= level:
                stack.pop()
            enclosing = stack[-1][1] if stack else ALWAYS
            presence = enclosing | own_presence(section.condition, questions)
            self._section_enclosing.append(enclosing)
            self._section_presence.append(presence)
            stack.append((level, presence))
        self._own_conditions: dict[tuple[int | None, int, int | None], Presence] = {}
        self._items: dict[tuple[int | None, int], list[tuple[int, ...]]] = {}
        for found in markers:
            if not found.placed(template):
                continue
            if not found.marker or not found.marker.condition:
                continue
            key = self._unit(found.section, found.block, found.fragment)
            if key is not None:
                self._own_conditions[key] = own_presence(found.marker.condition, questions)

    def _unit(
        self, section: int | None, block: int, fragment: int | None
    ) -> tuple[int | None, int, int | None] | None:
        """The key of the unit holding *fragment* of a block: a list item
        (section, block, the item's number), a paragraph (section, block,
        None), or None for a block that carries no condition."""
        kind = self._blocks[0 if section is None else section + 1][block].kind
        if kind in LIST_KINDS:
            items = self._fragment_items(section, block, fragment)
            return (section, block, items[-1]) if items else None
        if kind in PARAGRAPH_KINDS:
            return section, block, None
        return None

    def _fragment_items(self, section: int | None, block: int, fragment: int | None) -> tuple[int, ...]:
        """The items of a list block that *fragment* of it is in, outermost
        first (``definitions.list_fragments``)."""
        key = (section, block)
        if key not in self._items:
            from ..definitions import list_fragments  # a cycle at import time (find_markers)

            the_block = self._blocks[0 if section is None else section + 1][block]
            self._items[key] = [items for _text, _position, items in list_fragments(the_block)]
        paths = self._items[key]
        return paths[fragment] if fragment is not None and 0 <= fragment < len(paths) else ()

    def enclosing(self, section: int) -> Presence:
        """The presence of the sections enclosing a section."""
        return self._section_enclosing[section]

    def enclosing_unit(self, section: int | None, block: int, fragment: int | None) -> Presence:
        """The presence of the units enclosing the text at *fragment* of a
        block: its sections, and the list items its item is nested in
        (§15.3)."""
        presence = ALWAYS if section is None else self._section_presence[section]
        if self._blocks[0 if section is None else section + 1][block].kind not in LIST_KINDS:
            return presence
        for item in self._fragment_items(section, block, fragment)[:-1]:
            presence |= self._own_conditions.get((section, block, item), ALWAYS)
        return presence

    def own(self, section: int | None, block: int, fragment: int | None) -> Presence:
        """The condition a body unit carries itself (for condition-never-true)."""
        key = self._unit(section, block, fragment)
        return ALWAYS if key is None else self._own_conditions.get(key, ALWAYS)

    def presence(self, section: int | None, block: int | None = None, fragment: int | None = None) -> Presence:
        """The presence of a section (*block* None), or of the text at
        *fragment* of a block: its sections' conditions, those of the list
        items it is nested in, and its list item's or paragraph's own."""
        if block is None:
            return ALWAYS if section is None else self._section_presence[section]
        return self.enclosing_unit(section, block, fragment) | self.own(section, block, fragment)

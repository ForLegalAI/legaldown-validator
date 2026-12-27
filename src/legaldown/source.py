"""A LegalDown file as read: its blocks, with the place of every text in the source.

``read_file`` gives the parts of one file (``SourceFile``): the frontmatter's
values, and the body as a tree of ``Node`` and ``Item``, the same blocks the
model holds (``parser``), each with its lines, and each text of a heading,
paragraph or table cell as a ``Text`` that knows the offset in the source of each of
its characters. The validator and assembly work on it.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from .definitions import DefinitionAnchor, find_definition_anchors
from .frontmatter import Frontmatter
from .inline import Inline, scan
from .markdown import (
    FENCE_OPEN_RE,
    advance_column,
    closes_fence,
    indent_width,
    is_blank,
    is_drafting_marker,
    is_indented_code,
    item_marker_at,
    paragraph_text,
)
from .markers import Marker, Markers, read_markers
from .models import LIST_KINDS, PARAGRAPH_KINDS, Block, Document
from .parser import (
    ATX_HEADING_RE,
    CONTAINER_PREFIX_RE,
    MAX_QUOTE_DEPTH,
    _atx_text,
    _BlockSpan,
    _split_row,
    parse,
    quote_content,
)

#: The line under a paragraph that would make it a heading, in a quote or list item too.
_UNDERLINE_RE = re.compile(r"[ \t>]*(?:=+|-+)[ \t]*")


class Text:
    """The text of one heading, paragraph or table cell. ``offset(i)`` is where its
    character *i* stands in the file, ``line(i)`` on which line."""

    __slots__ = ("text", "node", "file", "_at", "_source", "_scan", "_markers", "_anchors")

    def __init__(self, text: str, pieces: list[tuple[int, int]], node: Node, file: SourceFile) -> None:
        self.text = text
        self.node = node
        self.file = file
        #: Where each piece written without a gap begins: in the text, and in the source.
        self._at = [at for at, _source in pieces]
        self._source = [source for _at, source in pieces]
        self._scan: Inline | None = None
        self._markers: Markers | None = None
        self._anchors: list[DefinitionAnchor] | None = None

    def offset(self, index: int) -> int:
        """The offset in the file of the character at *index*."""
        piece = bisect_right(self._at, index) - 1
        return self._source[piece] + index - self._at[piece]

    def end_offset(self, index: int) -> int:
        """The offset in the file just after the character before *index*."""
        return self.offset(index - 1) + 1 if index else self.offset(0)

    def line(self, index: int = 0) -> int:
        return self.file.line_at(self.offset(index)) if self._at else self.node.start

    @property
    def scan(self) -> Inline:
        if self._scan is None:
            self._scan = scan(self.text)
        return self._scan

    @property
    def markers(self) -> Markers:
        """Its marker syntax, wherever a marker may stand or not (§5.7, §T3)."""
        if self._markers is None:
            self._markers = read_markers(self.scan)
        return self._markers

    @property
    def definitions(self) -> list[DefinitionAnchor]:
        if self._anchors is None:
            self._anchors = find_definition_anchors(self.text, found=self.scan) if "{{def:" in self.text else []
        return self._anchors


@dataclass(eq=False, slots=True)
class Item:
    """A list item: the lines ``[start, end)`` it takes, its marker (*number* as
    written, or None for a bullet), the offset and column where the marker stands and
    where the text of the item begins. In a block quote only the lines are known."""

    parent: Node
    start: int
    end: int
    number: str | None = None
    offset: int = -1
    column: int = -1
    content_offset: int = -1
    content_column: int = -1
    nodes: list[Node] = field(default_factory=list)

    @property
    def first_paragraph(self) -> Text | None:
        """The text of the paragraph the item opens with, whose end is a marker position (§5.7)."""
        first = next((node for node in self.nodes if node.kind != "link_definition"), None)
        return first.texts[0] if first is not None and first.kind == "paragraph" and first.texts else None


@dataclass(eq=False, slots=True)
class Node:
    """A block: its *kind*, and the lines ``[start, end)`` it takes, counted from 1.
    The kinds are ``section`` (a heading that opens one), ``heading`` (one in an item or
    quote), ``paragraph``, ``rule``, ``code``, ``html``, ``quote``, ``ordered_list``,
    ``unordered_list``, ``table`` and ``link_definition``."""

    kind: str
    start: int
    end: int
    #: What it is in: an item, a quote, or None at the top level of the file.
    parent: Item | Node | None = None
    #: The section it stands in directly or not (None: before the first heading).
    section: Section | None = None
    #: How many block quotes and how many list items it is in.
    quotes: int = 0
    items_deep: int = 0
    level: int = 0
    #: The literal text of a code or HTML block, and a quote's content.
    raw: str = ""
    texts: list[Text] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    nodes: list[Node] = field(default_factory=list)
    #: A table's cells by row, the header row first, and the line of each row.
    rows: list[tuple[int, list[Text]]] = field(default_factory=list)
    #: An underline that would make the paragraph before this rule a heading (§4.1).
    underline: bool = False
    note: bool = False  # a drafting note at the top level of the file (§T6)

    @property
    def is_list(self) -> bool:
        return self.kind in LIST_KINDS

    @property
    def top_level(self) -> bool:
        return self.parent is None

    def walk(self) -> Iterator[Node]:
        """This block and every block in it, in document order."""
        stack: list[Node] = [self]
        while stack:
            node = stack.pop()
            yield node
            inner = [child for item in node.items for child in item.nodes] + node.nodes
            stack.extend(reversed(inner))

    @property
    def in_note(self) -> bool:
        node: Item | Node | None = self
        while node is not None:
            if isinstance(node, Node) and node.note:
                return True
            node = node.parent
        return False


@dataclass(eq=False, slots=True)
class Section:
    """A heading that opens a section, with the blocks up to the next heading."""

    index: int
    heading: Node
    nodes: list[Node] = field(default_factory=list)
    #: The section it is a subsection of, in the same file.
    parent: Section | None = None

    @property
    def level(self) -> int:
        return self.heading.level

    @property
    def text(self) -> Text:
        return self.heading.texts[0]

    @property
    def marker(self) -> Marker:
        return self.text.markers.marker or Marker()


class SourceFile:
    """One LegalDown file as read. *name* is the path by which diagnostics name it."""

    def __init__(
        self, source: str, name: str = "", *, document: Document | None = None, positioned: bool = True
    ) -> None:
        self.name = name
        #: False for the text of a document built or changed in code, whose lines are no file's.
        self.positioned = positioned
        self.document = document if document is not None else parse(source, filename=name, on_frontmatter_error="keep")
        source_map = self.document.source_map
        self.lines: list[str] = source_map.lines
        #: The text of the file: LF line endings, no byte order mark.
        self.source = "\n".join(self.lines)
        self.starts = [0]
        for line in self.lines[:-1]:
            self.starts.append(self.starts[-1] + len(line) + 1)
        self.frontmatter: Frontmatter | None = source_map.frontmatter
        #: The line the body begins on.
        self.body_line: int = source_map.body_start + 1
        self.preamble: list[Node] = []
        self.sections: list[Section] = []
        self._build(source_map.layout)

    def line_at(self, offset: int) -> int:
        return bisect_right(self.starts, offset)

    def nodes(self) -> Iterator[Node]:
        """Every block of the body, headings of sections included, in document order."""
        for top in self.top_level():
            yield from top.walk()

    def top_level(self) -> Iterator[Node]:
        yield from self.preamble
        for section in self.sections:
            yield section.heading
            yield from section.nodes

    @property
    def readable(self) -> bool:
        """False when the frontmatter could not be read (frontmatter-invalid-yaml)."""
        return self.frontmatter is None or self.frontmatter.error is None

    @classmethod
    def of(cls, document: Document) -> SourceFile:
        """*document* as a file: the source it was parsed from, or, for one built in
        code or changed since, the source it would be written as."""
        source_map = document.source_map
        if source_map is not None and (document.frontmatter_error is not None or source_map.unchanged(document)):
            return cls("", document.filename or "", document=document)
        from .serializer import serialize  # (which builds on the parser, as this module does)

        return cls(serialize(document), document.filename or "", positioned=False)

    # ── Building ──────────────────────────────────────────────────

    def _build(self, layout: Any) -> None:
        base = self.body_line
        self.preamble = self._nodes(self.document.preamble, layout.preamble, base, None, None)
        open_sections: list[Section] = []
        for index, (section, (heading, spans)) in enumerate(
            zip(self.document.sections, layout.sections, strict=True)
        ):
            line = base + heading.start
            node = Node("section", line, line + 1, level=section.level)
            written = self.lines[line - 1]
            match = ATX_HEADING_RE.match(written)
            text = _atx_text(match.group(2) or "") if match else ""
            at = written.find(text, match.start(2)) if match and text else len(written)
            node.texts = [Text(text, [(0, self.starts[line - 1] + at)], node, self)]
            while open_sections and open_sections[-1].level >= node.level:
                open_sections.pop()
            found = Section(index, node, parent=open_sections[-1] if open_sections else None)
            open_sections.append(found)
            node.section = found
            found.nodes = self._nodes(section.blocks, spans, base, None, found)
            self.sections.append(found)

    def _nodes(
        self, blocks: Any, spans: Any, base: int, parent: Item | Node | None, section: Section | None,
        quotes: int = 0, items: int = 0,
    ) -> list[Node]:
        """The nodes of *blocks*, whose *spans* count their lines from line *base*."""
        nodes: list[Node] = []
        for block, span in zip(blocks, spans, strict=True):
            kind = "paragraph" if block.kind in PARAGRAPH_KINDS else block.kind
            node = Node(kind, base + span.start, base + span.end, parent, section, quotes, items)
            if kind == "paragraph":
                node.texts = [self._paragraph(block, node)]
            elif kind == "heading":
                node.level = block.level
                node.texts = [self._line_text(block.text, node)]
            elif kind == "table":
                self._table(block, node)
            elif kind in LIST_KINDS:
                self._list(block, span, base, node)
            elif kind == "quote":
                self._quote(block, node)
            elif kind == "rule":
                node.underline = (
                    bool(nodes) and nodes[-1].kind == "paragraph" and nodes[-1].end == node.start
                    and _UNDERLINE_RE.fullmatch(self.lines[node.start - 1]) is not None
                )
            else:
                node.raw = block.text
            nodes.append(node)
        return nodes

    def _paragraph(self, block: Block, node: Node) -> Text:
        written = self.lines[node.start - 1:node.end - 1]
        text = block.text if node.parent is not None else paragraph_text(written)
        pieces = []
        at = 0
        number = 0
        for part in text.split("\n"):
            while number < len(written) - 1 and is_blank(written[number]):
                number += 1  # (a list too deep to read is one text, without its blank lines)
            if number >= len(written):
                break
            pieces.append((at, self.starts[node.start - 1 + number] + _place(written[number], part)))
            at += len(part) + 1
            number += 1
        return Text(text, pieces or [(0, self.starts[node.start - 1])], node, self)

    def _line_text(self, text: str, node: Node) -> Text:
        written = self.lines[node.start - 1]
        hashes = re.search(r"#+(?=[ \t]|$)", written)
        at = written.find(text, hashes.end()) if hashes and text else len(written)
        return Text(text, [(0, self.starts[node.start - 1] + max(at, 0))], node, self)

    def _table(self, block: Block, node: Node) -> None:
        for number, cells in enumerate([block.headers, None, *block.rows]):
            if cells is None:
                continue  # the delimiter row
            line = node.start + number
            written = self.lines[line - 1]
            begin = 0 if node.parent is None else _row_start(written, cells)
            texts = []
            for pieces, text in _cells(written, begin):
                pieces = [(at, self.starts[line - 1] + offset) for at, offset in pieces]
                texts.append(Text(text, pieces, node, self))
            node.rows.append((line, texts))
            node.texts.extend(texts)

    def _list(self, block: Block, span: Any, base: int, node: Node) -> None:
        for item, item_span in zip(block.items, span.items, strict=True):
            found = Item(node, base + item_span.start, base + item_span.end)
            if not node.quotes:
                self._marker(found, node)
            found.nodes = self._nodes(
                item.blocks, item_span.blocks, base, found, node.section, node.quotes, node.items_deep + 1
            )
            node.items.append(found)

    def _marker(self, item: Item, node: Node) -> None:
        written = self.lines[item.start - 1]
        line_start = self.starts[item.start - 1]
        around = node.parent
        position = 0
        if isinstance(around, Item) and around.start == item.start and around.content_offset >= 0:
            position = around.content_offset - line_start  # a list in the item's own line: `- - text`
        column = advance_column(0, written[:position])
        lead = len(written[position:]) - len(written[position:].lstrip(" \t"))
        marker = item_marker_at(written, position + lead, advance_column(column, written[position:position + lead]))
        if marker is None:
            return
        item.number = marker.number
        item.offset, item.column = line_start + marker.start, marker.start_column
        item.content_offset, item.content_column = line_start + marker.cut, marker.column

    def _quote(self, block: Block, node: Node) -> None:
        node.raw = block.text
        first = block.text.split("\n", 1)[0]
        node.note = node.parent is None and is_drafting_marker(first)
        if node.quotes >= MAX_QUOTE_DEPTH:  # (too deep to read into blocks: one paragraph, as `quote_blocks` has it)
            blocks = [Block(kind="paragraph", text=block.text)] if block.text.strip() else []
            spans = [_BlockSpan("paragraph", 0, node.end - node.start)] if blocks else []
        else:
            blocks, spans = quote_content(block.text, node.quotes + node.items_deep + 1)
        node.nodes = self._nodes(blocks, spans, node.start, node, node.section, node.quotes + 1, node.items_deep)


def _place(written: str, part: str) -> int:
    """Where *part*, a line of a paragraph's text, begins in the line it is *written* on."""
    end = len(written)
    if not written.endswith(part):
        end = len(written.rstrip(" \t"))
        if not written.endswith(part, 0, end):
            return max(written.rfind(part), 0)
    return end - len(part)


def _row_start(written: str, cells: list[str]) -> int:
    """Where the table row *cells* begins on its line, after the markers of what it is in."""
    ends = [0]
    prefix = CONTAINER_PREFIX_RE.match(written).end()  # type: ignore[union-attr]
    ends += [at for at in range(1, prefix + 1) if written[at - 1] in " \t>-+*.)"]
    for at in ends:
        found = _split_row(written[at:])
        if found + [""] * (len(cells) - len(found)) == cells:
            return at
    return prefix


def _cells(written: str, begin: int) -> Iterator[tuple[list[tuple[int, int]], str]]:
    """The cells of the row that begins at *begin* (``parser._split_row``): the
    pieces of each one's text (``Text``), by offsets in the line, and the text."""
    end = len(written.rstrip(" \t"))
    begin += len(written[begin:end]) - len(written[begin:end].lstrip(" \t"))
    begin += written.startswith("|", begin)
    bounds = []
    start = begin
    for at in range(begin, end):
        if written[at] == "|" and (at == begin or written[at - 1] != "\\"):
            bounds.append((start, at))
            start = at + 1
    if start < end or not bounds:
        bounds.append((start, end))
    for first, last in bounds:
        while first < last and written[first] in " \t":
            first += 1
        while last > first and written[last - 1] in " \t":
            last -= 1
        pieces = [(0, first)]
        text: list[str] = []
        length = 0
        at = first
        while (escape := written.find("\\|", at, last)) >= 0:
            text.append(written[at:escape])
            length += escape - at
            pieces.append((length, escape + 1))
            at = escape + 1
            # (the pipe itself is text: the next search begins after it)
            text.append("|")
            length += 1
            at += 1
        text.append(written[at:last])
        yield pieces, "".join(text)


def is_fenced(node: Node) -> bool:
    return node.kind == "code" and not is_indented_code(node.raw)


def fence_is_closed(node: Node) -> bool:
    """True if a fenced code block has its closing line (§8.7)."""
    lines = node.raw.split("\n")
    opening = FENCE_OPEN_RE.match(lines[0])
    return opening is None or (len(lines) > 1 and closes_fence(lines[-1], opening.group("fence")))


__all__ = [
    "Item", "Node", "Section", "SourceFile", "Text", "fence_is_closed", "indent_width", "is_blank", "is_fenced",
]

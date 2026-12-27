"""Where the parts of a parsed document lie in its file: ``SourceMap``, which
``parse`` makes, and ``SourceLayout``, its public form (``Document.layout``)."""
from __future__ import annotations

from array import array
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .markdown import LINE_ENDING_RE

if TYPE_CHECKING:
    from .frontmatter import Frontmatter
    from .models import Block, Document


def _block_shape(block: Block) -> tuple[Any, ...]:
    """What a source map describes of *block*: its kind, the length of each
    of its texts, and its items' blocks."""
    return (
        block.kind,
        *(len(text) for text in (block.text, block.prefix, block.suffix, block.term, block.target, block.label, block.title)),
        tuple(len(cell) for row in [block.headers, *block.rows] for cell in row),
        tuple(tuple(_block_shape(child) for child in getattr(item, "blocks", ())) for item in block.items),
    )


def document_shape(document: Document) -> tuple[Any, ...]:
    """The shape of *document*'s body — its blocks, their items, the length
    of their texts — which a source map describes and a document changed
    after parsing may no longer have."""
    return tuple(
        tuple(_block_shape(block) for block in blocks)
        for blocks in (document.preamble, *(section.blocks for section in document.sections))
    )


def document_content(document: Document) -> int:
    """A digest of what *document* says, which a changed document no longer has."""
    return hash(repr((document.metadata, document.preamble, document.sections)))


@dataclass(frozen=True, slots=True)
class BlockSpan:
    """Where a block lies in the file: lines ``[start, end)``, counted from 1.
    *kind* is the block's. *items*: a list's items, each with where it lies
    (the items of the list itself; a nested list's are in its item's blocks)."""

    kind: str
    start: int
    end: int
    items: tuple[ItemSpan, ...] = ()


@dataclass(frozen=True, slots=True)
class ItemSpan:
    """Where a list item lies in the file: lines ``[start, end)``, its marker's
    line first, and where each block of its content lies."""

    start: int
    end: int
    blocks: tuple[BlockSpan, ...]


@dataclass(frozen=True, slots=True)
class HeadingSpan:
    """Where a heading lies in the file: lines ``[start, end)``, and the line
    its marker is on (§5.2, §T3), which is its own."""

    start: int
    end: int
    marker_line: int


@dataclass(frozen=True, slots=True)
class SectionSpan:
    """Where a section's heading lies, and its top-level blocks."""

    heading: HeadingSpan
    blocks: tuple[BlockSpan, ...]


@dataclass(frozen=True, slots=True)
class SourceLayout:
    """Where a parsed document's parts lie in its file (``Document.layout``),
    in lines counted from 1: each span is the lines ``[start, end)``, its end
    exclusive — the line after its last — and the blank lines between parts
    belong to none, but for those between a list's items, which the item
    before holds. The frontmatter is ``(start, end)`` with its ``---``
    lines, or None without one; then the preamble's blocks (§4.4); each
    section's heading and blocks, in the document's order, so that
    ``sections[n]`` is ``Document.sections[n]``'s."""

    frontmatter: tuple[int, int] | None
    preamble: tuple[BlockSpan, ...]
    sections: tuple[SectionSpan, ...]


@dataclass(slots=True)
class SourceMap:
    """Where a parsed document's frontmatter, headings and blocks lie. It
    describes the source as parsed: a document changed afterwards no longer
    fits it (``fits``, ``unchanged``)."""

    #: The source's lines, after its line endings were read as LF.
    lines: list[str]
    #: The index in ``lines`` of the body's first line.
    body_start: int
    #: The frontmatter as read, or None without one.
    frontmatter: Frontmatter | None
    #: Where the parser found the body's headings and blocks (``parser._Layout``).
    layout: Any
    #: ``document_shape`` of the document as parsed.
    shape: tuple[Any, ...]
    #: ``document_content`` of the document as parsed.
    content: int
    #: The offset of each line of ``lines`` in the source as given to ``parse`` (``line_starts``, #150):
    #: given by ``parse`` when that source starts with a byte-order mark or ends a line at CR, so that
    #: ``lines`` joined with LF is not it; else worked out from ``lines`` once asked for.
    starts: Sequence[int] | None = field(default=None, compare=False, repr=False)


    def fits(self, document: Document) -> bool:
        """True if *document* still has the shape it was parsed with."""
        return self.shape == document_shape(document)

    def unchanged(self, document: Document) -> bool:
        """True if *document* still says what the source does."""
        return self.content == document_content(document)

    def heading(self, section: int) -> int:
        """The first line of section *section*'s heading."""
        # Not ``layout.headings[section]``, which lists every heading for each
        # call: a document of thousands of duplicate titles would be quadratic (#94).
        return self.body_start + self.layout.sections[section][0].start + 1

    def span(self, section: int | None, index: int) -> Any:
        """Where top-level block *index* of the preamble (*section* None) or
        of a section lies (``parser._BlockSpan``, body lines from 0)."""
        spans = self.layout.preamble if section is None else self.layout.sections[section][1]
        return spans[index]

    def block(self, section: int | None, index: int) -> int:
        """The first line of a top-level block."""
        return self.body_start + self.span(section, index).start + 1

    def to_layout(self) -> SourceLayout:
        """``layout`` as the public ``SourceLayout``, in file lines."""
        frontmatter = None if self.frontmatter is None else (1, self.frontmatter.last_line + 1)
        return _public_layout(self.layout, self.body_start + 1, frontmatter)

    def item(self, section: int | None, index: int, item: int) -> int:
        """The line of list item *item* of top-level block *index* of a
        section (or of the preamble): its marker's line. Items are numbered
        in pre-order among all the list's items, nested ones included
        (``definitions.list_fragments``)."""
        span = self.span(section, index)
        if not span.items:
            raise ValueError("not a list")
        found = [each for top in span.items for each in _preorder(top)]
        if not 0 <= item < len(found):
            raise IndexError(f"list item {item} out of range")
        return self.body_start + found[item].start + 1


def _preorder(item: Any) -> Iterator[Any]:
    """The item span *item*, then the item spans of the lists in its
    blocks, each in the same order."""
    yield item
    for block in item.blocks:
        for inner in block.items:
            yield from _preorder(inner)


def _public_layout(layout: Any, base: int, frontmatter: tuple[int, int] | None) -> SourceLayout:
    """The parser's *layout* (body lines from 0) as a ``SourceLayout`` whose
    lines are counted from *base*, the line of the body's first."""

    def block(span: Any) -> BlockSpan:
        return BlockSpan(span.kind, base + span.start, base + span.end, tuple(item(each) for each in span.items))

    def item(span: Any) -> ItemSpan:
        return ItemSpan(base + span.start, base + span.end, tuple(block(each) for each in span.blocks))

    return SourceLayout(
        frontmatter,
        tuple(block(each) for each in layout.preamble),
        tuple(
            SectionSpan(
                HeadingSpan(base + heading.start, base + heading.end, base + heading.marker_line),
                tuple(block(each) for each in blocks),
            )
            for heading, blocks in layout.sections
        ),
    )


def written_line_starts(written: str) -> Sequence[int]:
    """The offset in *written*, a source as given to ``parse``, of each of its lines as the parser
    reads them (``SourceMap.line_starts``): after a byte-order mark, and after each line ending, LF, CR
    or CRLF."""
    first = 1 if written.startswith("\ufeff") else 0
    return array("q", [first, *(match.end() for match in LINE_ENDING_RE.finditer(written, first))])


def body_layout(text: str) -> SourceLayout:
    """Where the parts of *text* lie, read as a document body alone: a
    ``SourceLayout`` of lines counted from 1 at the start of *text*, with no
    frontmatter — a ``---`` first line is a thematic break, not the opening
    of one. For text a tool holds apart from the file it came from, such as
    an editor's field; ``Document.layout`` is the layout of a parsed
    document. Line endings are LF, CR or CRLF, as the parser reads them."""
    from .parser import _layout  # the parser builds on this module

    lines = LINE_ENDING_RE.sub("\n", text).split("\n")
    if lines[-1] == "":
        lines.pop()  # the last line's ending, not a line
    return _public_layout(_layout(lines), 1, None)


def source_layout(document: Document) -> SourceLayout | None:
    """``Document.layout``: where *document*'s parts lie in the source it was
    parsed from; None without a source map, or when the document no longer
    has the shape it was parsed with."""
    source_map = document.source_map
    if source_map is None or not source_map.fits(document):
        return None
    return source_map.to_layout()


def line_of(document: Document, section: int | None, block: int | None, item: int | None) -> int | None:
    """``Document.line_of``."""
    from .models import LIST_KINDS, list_items

    if section is not None and not 0 <= section < len(document.sections):
        raise IndexError(f"section {section} out of range")
    if block is None and item is not None:
        raise ValueError("a list item is named by its block")
    if block is None and section is None:
        raise ValueError("the preamble has no heading")
    if block is not None:
        blocks = document.preamble if section is None else document.sections[section].blocks
        if not 0 <= block < len(blocks):
            raise IndexError(f"block {block} out of range")
        if item is not None:
            if blocks[block].kind not in LIST_KINDS:
                raise ValueError("not a list")

            def count(items: list[Any]) -> int:
                return sum(
                    1 + sum(count(list_items(child)) for child in each.blocks if child.kind in LIST_KINDS)
                    for each in items
                )

            if not 0 <= item < count(list_items(blocks[block])):
                raise IndexError(f"list item {item} out of range")
    source_map = document.source_map
    if source_map is None or not source_map.fits(document):
        return None
    if block is None:
        return source_map.heading(section)  # type: ignore[arg-type]
    if item is None:
        return source_map.block(section, block)
    return source_map.item(section, block, item)

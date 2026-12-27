"""legaldown.syntax — Reading LegalDown source: directives, markers, definitions, blocks.

What a tool needs to read the text of a document the way the validator does.
``scan`` reads the text of one heading, paragraph or table cell (§11.4): its
directives, comments, code spans, links and raw HTML, by offsets. ``read_markers`` finds
the anchor or condition marker that ends it (§5.7, §T3), and ``find_definition_anchors``
the terms it defines (§7.2). ``SourceFile`` gives the blocks of a whole file with their lines, and each of
those texts with the place of every character in the file. The other way, ``render_block``
and ``render_item`` write a block or list item back as LegalDown source.

This module is part of the supported API and covered by semantic versioning.
Every name here is the validator's own object, not a copy, so a tool that
reads source with it finds what the validator finds. Import them from here;
the modules they are defined in are internal and may be reorganised.

    from legaldown import load
    from legaldown.syntax import SourceFile

    file = SourceFile.of(load("contract.lgd"))
    for node in file.nodes():
        for text in node.texts:
            for directive in text.scan.directives:
                print(text.line(directive.start), directive.source)
"""
from __future__ import annotations

from .definitions import (
    DefinitionAnchor,
    DefinitionRef,
    Fragment,
    ListFragment,
    block_fragments,
    collect_definitions,
    definition_lookup,
    find_definition_anchors,
    id_term,
    list_fragments,
    text_fragments,
)
from .directives import Directive, format_value, is_escaped, iter_directives
from .inline import Inline, Link, scan
from .markdown import (
    FENCE_OPEN_RE,
    LINE_ENDING_RE,
    CodeContent,
    closes_fence,
    code_content,
    comment_spans,
    dedent,
    fence_end,
    indent_width,
    normalize_label,
    strip_comments,
    strip_text,
)
from .markers import Marker, Markers, format_marker, parse_marker, read_markers
from .models import item_text, list_items
from .parser import (
    DirectiveLocation,
    collect_source_directives,
    drafting_note_blocks,
    is_drafting_note,
    iter_document_directives,
    quote_blocks,
)
from .positions import BlockSpan, HeadingSpan, ItemSpan, SectionSpan, SourceLayout, body_layout
from .serializer import render_block, render_item
from .source import Item, Node, Section, SourceFile, Text

__all__ = [
    # The text of a heading, paragraph or table cell (§11.4)
    "scan",
    "Inline",
    "Link",
    # Directives (§11)
    "Directive",
    "iter_directives",
    "is_escaped",
    "format_value",
    "collect_source_directives",
    "iter_document_directives",
    "DirectiveLocation",
    # Markers (§5.7, §T3)
    "Marker",
    "Markers",
    "read_markers",
    "parse_marker",
    "format_marker",
    # A file with the place of everything in it
    "SourceFile",
    "Section",
    "Node",
    "Item",
    "Text",
    # Where text is in the model: fragments, lists, quotes
    "Fragment",
    "ListFragment",
    "block_fragments",
    "list_fragments",
    "text_fragments",
    "quote_blocks",
    "is_drafting_note",
    "drafting_note_blocks",
    "code_content",
    "CodeContent",
    "list_items",
    "item_text",
    # Definitions in the source (§7): the terms a document defines, and where
    "collect_definitions",
    "DefinitionRef",
    "definition_lookup",
    "id_term",
    "find_definition_anchors",
    "DefinitionAnchor",
    # A block or list item written as LegalDown source
    "render_block",
    "render_item",
    # Markdown
    "LINE_ENDING_RE",
    "comment_spans",
    "strip_comments",
    "FENCE_OPEN_RE",
    "closes_fence",
    "fence_end",
    "dedent",
    "indent_width",
    "strip_text",
    "normalize_label",
    # Where a parsed document's parts are in its file (``Document.layout``),
    # and where a body text's are (``body_layout``)
    "body_layout",
    "SourceLayout",
    "SectionSpan",
    "HeadingSpan",
    "BlockSpan",
    "ItemSpan",
]

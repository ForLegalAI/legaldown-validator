"""The tooling surface: ``legaldown.grammar`` and ``legaldown.syntax``, the
semver-covered home of what tools that read LegalDown source need."""
from __future__ import annotations

import importlib

import pytest

import legaldown
import legaldown.grammar as grammar
import legaldown.syntax as syntax
from legaldown import parse, serialize

GRAMMAR = [
    "SPEC_VERSION", "LEGALDOWN_SUFFIXES", "is_legaldown", "RULES", "RENDERER_RULES",
    "KNOWN_DIRECTIVES", "DIRECTIVE_PARAMS", "PLACEHOLDER_TYPE_PARAMS", "VALUE_TYPES", "DECISION_TYPES",
    "DURATION_UNITS", "VALID_DURATION_UNITS", "KNOWN_CURRENCIES", "ISO_639_1_CODES", "DELIMITER_PAIRS",
    "LIST_KINDS", "PARAGRAPH_KINDS", "MAX_QUOTE_DEPTH", "MAX_LIST_DEPTH",
    "IDENTIFIER_RE", "is_identifier", "slugify_identifier", "generate_identifier",
    "is_number", "is_valid_iso_date", "money_problem", "is_amount_ambiguous", "duration_problem", "text_problem",
    "parse_condition", "Condition", "Questions", "Presence", "ALWAYS",
]

SYNTAX = [
    "scan", "Inline", "Link", "Directive", "iter_directives", "is_escaped", "format_value",
    "collect_source_directives", "iter_document_directives", "DirectiveLocation",
    "Marker", "Markers", "read_markers", "parse_marker", "format_marker",
    "SourceFile", "Section", "Node", "Item", "Text",
    "Fragment", "ListFragment", "block_fragments", "list_fragments", "text_fragments",
    "quote_blocks", "is_drafting_note", "drafting_note_blocks", "code_content", "CodeContent", "list_items", "item_text",
    "collect_definitions", "DefinitionRef", "definition_lookup", "id_term", "find_definition_anchors", "DefinitionAnchor",
    "render_block", "render_item",
    "LINE_ENDING_RE", "comment_spans", "strip_comments", "FENCE_OPEN_RE",
    "closes_fence", "fence_end", "dedent", "indent_width", "strip_text", "normalize_label",
    "body_layout", "SourceLayout", "SectionSpan", "HeadingSpan", "BlockSpan", "ItemSpan",
]


@pytest.mark.parametrize(("module", "names"), [(grammar, GRAMMAR), (syntax, SYNTAX)], ids=["grammar", "syntax"])
def test_the_public_names_are_these_and_exist(module, names):
    assert sorted(module.__all__) == sorted(names)
    for name in names:
        assert getattr(module, name) is not None


@pytest.mark.parametrize("module", ["legaldown", "legaldown.grammar", "legaldown.syntax", "legaldown.validator"])
def test_a_star_import_is_exactly_the_public_names(module):
    namespace: dict = {}
    exec(f"from {module} import *", namespace)
    assert set(namespace) - {"__builtins__"} == set(importlib.import_module(module).__all__)


def test_a_block_and_an_item_are_written_as_the_serializer_writes_them():
    document = parse("---\ntitle: T\n---\n\n# A\n\nText **bold**.\n\n- one\n\n  two\n")
    [paragraph, listing] = document.sections[0].blocks
    assert syntax.render_block(paragraph) == "Text **bold**."
    item = syntax.render_item(listing.items[0])
    assert item == "one\n\ntwo"  # later lines are indented from the item's content column
    assert syntax.render_block(listing) == "- one\n\n  two"
    assert serialize(document).endswith(syntax.render_block(paragraph) + "\n\n" + syntax.render_block(listing) + "\n")


def test_the_source_layout_is_reached_from_the_document():
    # ``parser._layout`` gave body-relative spans; ``Document.layout()`` gives
    # file lines, and ``Document.line_of`` one of them.
    document = parse("---\ntitle: T\n---\n\n# A\n\nText.\n")
    layout = document.layout()
    assert isinstance(layout, syntax.SourceLayout)
    assert layout.sections[0].blocks[0].start == document.line_of(0, 0) == 7


def _spans(layout, shift=0):
    """Every span of *layout* as ``(what, start, end)``, moved up by *shift* lines."""

    def block(span):
        yield span.kind, span.start - shift, span.end - shift
        for item in span.items:
            yield "item", item.start - shift, item.end - shift
            for inner in item.blocks:
                yield from block(inner)

    found = [each for span in layout.preamble for each in block(span)]
    for section in layout.sections:
        heading = section.heading
        found.append(("heading", heading.start - shift, heading.end - shift))
        found.append(("marker", heading.marker_line - shift, 0))
        found.extend(each for span in section.blocks for each in block(span))
    return found


def test_body_layout_agrees_with_the_layout_of_a_document_shifted_by_its_body_start():
    body = "Pre.\n\n# A\n\nText\nmore\n\n1. one\n   - x\n   - y\n2. two\n\n> q\n\n## B\n\n| h |\n|---|\n| c |\n\nEnd.\n"
    source = "---\ntitle: T\nparties: []\n---\n\n" + body
    document = parse(source)
    layout = document.layout()
    start = document.line_of(None, 0) - 1
    assert start == 5
    assert layout.frontmatter == (1, 5)
    assert _spans(syntax.body_layout(body)) == _spans(layout, start)
    assert syntax.body_layout(body).frontmatter is None


def test_body_layout_counts_lines_from_the_start_of_the_text_and_reads_every_line_ending():
    assert syntax.body_layout("A\r\n\r\n# H\r\n\rText\r") == syntax.body_layout("A\n\n# H\n\nText\n")
    layout = syntax.body_layout("A\n\n# H\n\nText")
    assert (layout.preamble[0].start, layout.sections[0].blocks[0].start) == (1, 5)
    assert syntax.body_layout("") == syntax.SourceLayout(None, (), ())


def test_is_drafting_note_is_the_validators_and_reads_a_quote_block():
    from legaldown import Block

    assert syntax.is_drafting_note is legaldown.is_drafting_note
    assert syntax.is_drafting_note(Block(kind="quote", text="[!drafting]\nAdvise."))
    assert not syntax.is_drafting_note(Block(kind="quote", text="Advise."))
    assert not syntax.is_drafting_note(Block(kind="paragraph", text="[!DRAFTING]"))


# ── slugify_identifier(fallback=) ─────────────────────────────────


@pytest.mark.parametrize("text", ["Fees", "1st Term", "Zahlung & Frist", "Section"])
def test_the_fallback_does_not_change_a_text_with_an_identifier(text):
    assert grammar.slugify_identifier(text, fallback="") == grammar.slugify_identifier(text)
    assert grammar.slugify_identifier(text, fallback="") != ""


@pytest.mark.parametrize("text", ["", "—", "...", "条項"])
def test_a_text_without_an_identifier_yields_the_fallback(text):
    assert grammar.slugify_identifier(text, fallback="") == ""
    assert grammar.slugify_identifier(text, fallback="none") == "none"
    assert grammar.slugify_identifier(text) == "section"


# ── Values and conditions ─────────────────────────────────────────


@pytest.mark.parametrize(("value", "valid"), [
    ("48000.00 EUR", True), ("0 USD", True), ("48,000 EUR", False), ("-5 EUR", False), ("48000", False), ("5 eur", False),
])
def test_money_problem_is_empty_for_a_valid_value(value, valid):
    assert (grammar.money_problem(value) == "") is valid


@pytest.mark.parametrize(("value", "valid"), [("6 months", True), ("1.5 years", False), ("0 days", False), ("6 m", False), ("6", False)])
def test_duration_problem_is_empty_for_a_valid_value(value, valid):
    assert (grammar.duration_problem(value) == "") is valid


def test_questions_decide_conditions():
    questions = grammar.Questions({
        "vat": {"type": "boolean"}, "forum": {"type": "choice", "choices": {"courts": "Courts", "panel": "Panel"}},
    })
    courts, panel, vat = (grammar.parse_condition(each) for each in ("forum:courts", "forum:panel", "vat"))
    assert questions.condition_problem(courts) == "" and questions.condition_problem(grammar.parse_condition("forum")) != ""
    assert not questions.together(frozenset({courts}), frozenset({panel}))
    assert questions.together(frozenset({courts}), frozenset({vat}))
    assert questions.safe([frozenset({courts}), frozenset({panel})], grammar.ALWAYS)
    assert not questions.safe([frozenset({courts})], grammar.ALWAYS)


# ── Reading source ────────────────────────────────────────────────


def test_scan_finds_the_directives_that_are_recognized():
    found = syntax.scan("See {{ref: a}} and `{{ref: b}}` <!-- {{ref: c}} --> \\{{ref: d}} {{ref: e")
    assert [(each.name, each.positional, bool(each.malformed)) for each in found.directives] == [
        ("ref", "a", False), ("ref", None, True),
    ]


def test_read_markers_gives_the_marker_that_ends_a_text():
    found = syntax.read_markers(syntax.scan("Late fees apply. {#late when=vat} <!-- agreed -->"))
    assert (found.marker.identifier, found.marker.condition) == ("late", "vat")
    assert syntax.format_marker(found.marker) == "{#late when=vat}"


def test_a_source_file_says_where_its_texts_stand():
    source = "---\ntitle: T\n---\n\n# A {#a}\n\n- one\n  - two {{ref: a}}\n"
    file = syntax.SourceFile(source, "t.lgd")
    texts = [text for node in file.nodes() for text in node.texts]
    [text] = [each for each in texts if "ref" in each.text]
    at = text.text.index("{{")
    assert text.line(at) == 8 and source[text.offset(at):].startswith("{{ref: a}}")

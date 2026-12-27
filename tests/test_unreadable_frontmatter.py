"""Frontmatter that cannot be read does not stop the validation of the body (#43)."""
from __future__ import annotations

import pytest
import yaml

from legaldown import (
    Document,
    FrontmatterError,
    document_to_dict,
    load,
    parse,
    parse_template,
    save,
    serialize,
    validate,
)

#: Prose between two --- lines, as written by someone who meant a thematic break.
PROSE = ["*Important* notice", "`code`", "@x", "> q", "| a |", "[l](x)", "%x"]

#: A body whose one error, ref-broken, is on its fifth line.
_BODY = "# Scope\n\nText.\n\nSee {{ref: nope}}.\n"


def _kept(source: str) -> Document:
    return parse(source, on_frontmatter_error="keep")


def _rows(document: Document, **options):
    return [(d.rule, d.level, d.line) for d in validate(document, **options).diagnostics]


@pytest.fixture
def write(tmp_path):
    def _write(name: str, source: str):
        path = tmp_path / name
        path.write_text(source, encoding="utf-8")
        return path
    return _write


# ── The opt-in ─────────────────────────────────────────────────────

@pytest.mark.parametrize("block", PROSE)
def test_prose_between_two_rules_is_unreadable_by_default_and_kept_on_request(block):
    source = f"---\n{block}\n---\n\n{_BODY}"
    with pytest.raises(FrontmatterError) as raised:
        parse(source)
    document = _kept(source)
    assert document.frontmatter_error is not None
    assert document.frontmatter_error.line == raised.value.line
    assert str(document.frontmatter_error) == str(raised.value)
    # The block is the frontmatter, not body: it is there and holds nothing.
    assert document.metadata.frontmatter_absent is False
    assert document.preamble == []
    assert [s.title for s in document.sections] == ["Scope"]


def test_a_document_that_can_be_read_has_no_error_whatever_the_option():
    source = "---\ntitle: T\n---\n\n# A\n"
    assert parse(source).frontmatter_error is None
    assert _kept(source).frontmatter_error is None
    assert _kept(source) == parse(source)
    assert _kept("# No frontmatter\n").frontmatter_error is None


def test_the_error_is_not_part_of_equality():
    # Like the path: it describes the source, not what the document says.
    kept = _kept("---\n[x\n---\n# A\n")
    other = _kept("---\n[x\n---\n# A\n")
    kept.frontmatter_error = None
    assert kept == other


@pytest.mark.parametrize("value", ["", "Keep", "skip", None])
def test_any_other_value_of_the_option_is_refused(value):
    with pytest.raises(ValueError, match="on_frontmatter_error"):
        parse("# A\n", on_frontmatter_error=value)  # type: ignore[arg-type]


def test_the_default_of_parse_and_load_is_to_raise(tmp_path):
    source = "---\ntitle: [unclosed\n---\n\n# A\n"
    with pytest.raises(FrontmatterError):
        parse(source)
    file = tmp_path / "bad.lgd"
    file.write_text(source, encoding="utf-8")
    with pytest.raises(FrontmatterError):
        load(file)
    with pytest.raises(FrontmatterError):
        load(file, on_frontmatter_error="raise")
    assert load(file, on_frontmatter_error="keep").frontmatter_error is not None


# ── The diagnostics ────────────────────────────────────────────────

def test_an_error_without_a_line_of_its_own_is_the_opening_line():
    document = _kept("---\n*x*\n---\n# A\n")
    document.frontmatter_error.line = None
    assert _rows(document)[0] == ("frontmatter-invalid-yaml", "error", 1)


def test_the_first_heading_is_still_required_at_level_one():
    document = _kept("---\n@x\n---\n\n## Scope\n")
    assert [r for r, *_ in _rows(document)] == ["frontmatter-invalid-yaml", "heading-skip"]


def test_the_block_is_not_absent_frontmatter_and_not_a_missing_title():
    rules = [r for r, *_ in _rows(_kept("---\n@x\n---\n\n# A\n"))]
    assert rules == ["frontmatter-invalid-yaml"]
    assert {"frontmatter-absent", "title-missing", "sides-absent", "parties-minimum"}.isdisjoint(rules)


def test_nothing_is_marked_host_dependent():
    document = _kept("---\n@x\n---\n\n# A\n\n{{party: x}} {{ref: nope}}\n")
    assert not any(d.host_dependent for d in validate(document).diagnostics)


def test_the_final_check_still_applies_to_the_body():
    document = _kept("---\n@x\n---\n\n# A\n\nPay {{placeholder: fee, type=money}}.\n")
    assert [r for r, *_ in _rows(document, final=True)] == ["frontmatter-invalid-yaml", "placeholder-unfilled"]
    assert [r for r, *_ in _rows(document)] == ["frontmatter-invalid-yaml"]


# ── What the frontmatter would have declared is not reported ───────

#: Each uses what only the frontmatter declares: a party, a side, an attachment, a question.
_DECLARED = [
    "{{party: x}}",
    "{{side: x}}",
    "{{attach: x}}",
    '{{choose: q, a="x"}}',
    "## Clause {#c when=q:a}\n\nText.",
    "## Clause {#c when=q}\n\nText.",
    "{{placeholder: q}}",
]


def test_what_a_file_that_it_would_name_may_declare_is_not_reported():
    """§3.1: a definition may come from an attachment file or an earlier document, and a question from ``questions``."""
    body = "# A {when=a}\n\nx {when=b:c}\n\n{{term: nope}} {{ref: nope}} {{placeholder: yes}}\n"
    assert [r for r, *_ in _rows(_kept(f"---\n@x\n---\n\n{body}"))] == ["frontmatter-invalid-yaml"]


def test_an_identifier_that_nothing_can_declare_is_still_reported():
    assert sorted(r for r, *_ in _rows(_kept("---\n@x\n---\n\n# A\n\n{{term:}} {{term: No Id}} {{ref: 1}}\n"))) == [
        "frontmatter-invalid-yaml", "ref-broken", "term-undefined", "term-undefined",
    ]


# ── The tools that write ───────────────────────────────────────────

def test_the_dict_of_such_a_document_cannot_be_the_way_to_write_it_out():
    # document_to_dict is public: Document.from_dict(document_to_dict(d)) -> serialize
    # would write the empty frontmatter in place of the block.
    document = _kept("---\n@x\n---\n\n# A\n")
    with pytest.raises(FrontmatterError):
        Document.from_dict(document_to_dict(document))


def test_a_document_whose_error_is_cleared_can_be_written_again():
    document = _kept("---\n@x\n---\n\n# A\n")
    document.frontmatter_error = None
    document.metadata.title = "Fixed"
    assert serialize(document).startswith("---\ntitle: Fixed\n")


def test_a_document_built_from_a_dict_has_no_error():
    assert Document.from_dict({"sections": [{"title": "A", "level": 1}]}).frontmatter_error is None


# ── The command line ───────────────────────────────────────────────

# ── What the YAML reader refuses, and what is said of it ───────────

#: A character YAML does not allow fails the reader before it reads anything.
_CONTROL = "---\ntitle: A\x01b\n---\n\n# A\n\nSee {{ref: nope}}.\n"

_UNREADABLE = [
    ("title: [unclosed", 2),
    ('title: T\nsubtitle: "open\nlanguage: en', 3),
    ("title: Fixture\n  bad indent: [unclosed", 3),
    ("title: A\x01b", 2),
    ("title: T\nlanguage: \x00", 3),
    ("!!set {a, b}", 2),
    ("title: T\nquestions:\n  q:\n    default: !!bool maybe", None),
    ("a: " + "[" * 3000, None),
]


def test_the_line_of_a_character_the_reader_refuses_is_its_line_in_the_file():
    assert _kept("---\ntitle: T\nsubtitle: S\nlanguage: \x01\n---\n# A\n").frontmatter_error.line == 4


def test_the_error_kept_has_the_yaml_error_for_its_cause_as_raising_has():
    source = "---\ntitle: [unclosed\n---\n# A\n"
    with pytest.raises(FrontmatterError) as raised:
        parse(source)
    kept = _kept(source).frontmatter_error
    assert isinstance(raised.value.__cause__, yaml.YAMLError)
    assert type(kept.__cause__) is type(raised.value.__cause__)


def test_a_wrong_option_is_refused_before_a_file_is_read(tmp_path):
    with pytest.raises(ValueError, match="on_frontmatter_error"):
        load(tmp_path / "nope.lgd", on_frontmatter_error="Keep")  # type: ignore[arg-type]
    with pytest.raises(FileNotFoundError):
        load(tmp_path / "nope.lgd", on_frontmatter_error="keep")


# ── What a kept error holds, and where it is ───────────────────────

def test_a_value_its_tag_cannot_hold_is_reported_by_validate():
    document = _kept("---\ntitle: T\nquestions:\n  q:\n    default: !!bool maybe\n---\n# A\n")
    assert _rows(document)[0] == ("frontmatter-invalid-yaml", "error", 5)


def test_the_line_of_a_set_is_counted_the_same_way():
    assert _kept("---\n# a\n# b\n!!set {a, b}\n---\n").frontmatter_error.line == 4


# ── Writing, and the guard ─────────────────────────────────────────

def test_save_without_a_path_refuses_the_document_before_it_asks_for_one():
    document = _kept("---\n@x\n---\n# A\n")
    assert document.path is None
    with pytest.raises(FrontmatterError):
        save(document)


def test_the_guard_raises_a_frontmatter_error_whatever_was_stored():
    document = _kept("---\n@x\n---\n# A\n")
    document.frontmatter_error = ValueError("by hand")  # type: ignore[assignment]
    for write in (serialize, Document.to_dict, save):
        with pytest.raises(FrontmatterError, match="by hand") as raised:
            write(document)
        assert raised.value.line is None and isinstance(raised.value.__cause__, ValueError)


# ── Assembly, in the files it reads ────────────────────────────────

_ASSEMBLED = "---\ntitle: T\n---\n\n# A\n\n{{include: f.lgd}}\n"


def test_assembly_names_a_fragment_by_its_normalised_path():
    template = _ASSEMBLED.replace("f.lgd", "./sub/../f.lgd")
    (assembled,) = parse_template(template, resolve=lambda path: "---\n@x\n---\n\nText.\n").problems
    assert assembled.file == "f.lgd"


def _below(frames, call):
    """*call*'s result from *frames* deeper in the stack."""
    return call() if frames == 0 else _below(frames - 1, call)

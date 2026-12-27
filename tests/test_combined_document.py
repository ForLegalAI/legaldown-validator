"""A document with the files it is made of (§12, §16.11), and with those it is linked to (§7.5, §14)."""
from __future__ import annotations

import pytest

from legaldown import parse, serialize, validate


def _document(body: str, front: str = ""):
    return parse(f"---\ntitle: T\n{front}---\n\n{body}")


def _found(body: str, files: dict[str, str] | None = None, front: str = "", **options) -> set[tuple[str, str, int | None]]:
    result = validate(_document(body, front), resolve=(files or {}).get, **options)
    return {(each.rule, each.file, each.line) for each in result.diagnostics}


# ── Included files ────────────────────────────────────────────────


def test_an_included_file_is_part_of_the_document():
    files = {"part.lgd": '## Fees {#fees}\n\n"Fee" {{def: fee}} means x. See {{ref: a}}.\n'}
    result = validate(_document("# A {#a}\n\n{{include: part.lgd}}\n\n# B {#b}\n\n{{term: fee}}, {{ref: fees}}.\n"), resolve=files.get)
    assert result.diagnostics == []
    assert [(each.number, each.title) for each in result.index.sections] == [("1", "A"), ("1.1", "Fees"), ("2", "B")]
    assert result.index.definition_lookup == {"fee": "Fee"}


def test_a_problem_in_an_included_file_names_the_file_and_the_line_there():
    assert _found("# A {#a}\n\n{{include: part.lgd}}\n", {"part.lgd": "x\n\n{{ref: nowhere}}\n"}) == {("ref-broken", "part.lgd", 3)}


@pytest.mark.parametrize(("body", "files", "rule"), [
    ("{{include: p.lgd}}", {"p.lgd": "{{include: q.lgd}}\n", "q.lgd": "x\n"}, "include-nested"),
    ("{{include: p.lgd}}\n\n{{include: p.lgd}}", {"p.lgd": "x\n"}, "fragment-repeated"),
    ("{{include: p.lgd}}\n\n{{include: ./p.lgd}}", {"p.lgd": "x\n"}, "fragment-repeated"),
    ("{{include: p.lgd}}", {"p.lgd": "---\ntitle: P\n---\n\nx\n"}, "fragment-has-frontmatter"),
    ("{{include: p.lgd}}", {"p.lgd": "# H {#h}\n\nx\n"}, "fragment-heading-level"),
    ("See {{include: p.lgd}}.", {"p.lgd": "x\n"}, "include-not-alone"),
    ("- {{include: p.lgd}}", {"p.lgd": "x\n"}, "include-not-alone"),
    ("{{include: p.lgd}}", {}, "include-file-missing"),
    ("{{include: p.lgd}}", {"p.lgd": "## A {#a}\n\nx\n"}, "anchor-duplicate"),
])
def test_what_an_include_must_not_be(body, files, rule):
    assert rule in {each for each, _file, _line in _found(f"# A {{#a}}\n\n{body}\n", files)}


def test_a_document_without_a_folder_reads_nothing_and_says_so():
    result = validate(_document("# A {#a}\n\n{{include: part.lgd}}\n\n{{ref: maybe}}\n"))
    assert result.rules("error") == set()  # (the file may hold ``maybe``)
    [found] = [each for each in result.diagnostics if each.rule == "check-not-performed" and "part.lgd" in each.message]
    assert found.level == "warning"


def test_a_resolver_that_fails_is_not_hidden():
    def broken(path):
        raise RuntimeError("the store is down")

    with pytest.raises(RuntimeError, match="the store is down"):
        validate(_document("# A {#a}\n\n{{include: part.lgd}}\n"), resolve=broken)


# ── A fragment on its own ─────────────────────────────────────────


def test_a_fragment_names_what_the_document_may_settle():
    result = validate(parse("## Fees {#fees}\n\n{{party: acme}} pays, {{ref: a}}, {{date: 2026-13-01}}.\n"), fragment=True)
    assert {(each.rule, each.host_dependent) for each in result.diagnostics} == {
        ("party-unknown", True), ("ref-broken", True), ("date-invalid", False),
    }


def test_the_kinds_of_fragment():
    attachment = parse("## A {#a}\n\nx\n\n## B {#b when=q}\n\ny\n")
    result = validate(attachment, fragment=True, fragment_kind="attachment")
    assert all(each.host_dependent for each in result.diagnostics if each.level == "error")
    assert "template-fragment-invalid" in validate(attachment, fragment=True, fragment_kind="include").rules()


def test_the_fragment_options_are_checked():
    document = parse("x\n")
    with pytest.raises(ValueError, match="fragment"):
        validate(document, fragment_kind="include")
    with pytest.raises(ValueError, match="fragment"):
        validate(document, template=True)
    with pytest.raises(ValueError, match="'nope'"):
        validate(document, fragment=True, fragment_kind="nope")


def test_fragments_of_every_shape_and_kind_are_validated():
    for body in ("## A {#a}\n\nx\n", "x\n", "", "## A\n\n### B\n\nx\n\n## C\n", "x\n\n{{include: y.lgd}}\n\nz\n", "- a\n\n## B\n"):
        for kind in ("include", "attachment"):
            for template in (True, False, None):
                validate(parse(body), fragment=True, fragment_kind=kind, template=template)


# ── A document built in code ──────────────────────────────────────


def test_a_changed_document_is_checked_as_it_would_be_written():
    document = _document("# A {#a}\n\nSee {{ref: a}}.\n")
    assert validate(document).diagnostics == []
    document.sections[0].identifier = "b"
    [found] = validate(document).diagnostics
    assert (found.rule, found.line) == ("ref-broken", None)
    assert [(each.rule, each.line) for each in validate(parse(serialize(document))).diagnostics] == [("ref-broken", 7)]


# ── An amended document ───────────────────────────────────────────


def test_the_terms_of_the_amended_document_are_known():
    front = "amends:\n  title: O\n  file: original.lgd\n"
    original = '---\ntitle: O\n---\n\n# A {#a}\n\n"Fee" {{def: fee}} means x. {{term: fee}}\n'
    result = validate(_document("# S {#s}\n\n{{term: fee}}\n", front), resolve={"original.lgd": original}.get)
    assert result.diagnostics == [] and result.index.definition_lookup == {"fee": "Fee"}
    assert "term-undefined" in {rule for rule, _file, _line in _found("# S {#s}\n\n{{term: cost}}\n", {"original.lgd": original}, front)}


def test_documents_that_amend_each_other_are_an_error():
    front = "amends:\n  title: O\n  file: original.lgd\n"
    original = "---\ntitle: O\namends:\n  title: P\n  file: other.lgd\n---\n\n# A {#a}\n\nx\n"
    other = original.replace("other.lgd", "original.lgd")
    found = _found("# S {#s}\n\nx\n", {"original.lgd": original, "other.lgd": other}, front)
    assert "amends-cycle" in {rule for rule, _file, _line in found}


# ── A translation ─────────────────────────────────────────────────

_PAIR = "language: en\nauthoritative: en\ntranslations:\n  de: de.lgd\n"
_GERMAN = "---\ntitle: T\nlanguage: de\nauthoritative: en\ntranslations:\n  en: t.lgd\n---\n\n"


@pytest.mark.parametrize(("german", "rules"), [
    ("# Umfang {#scope}\n\nText.\n\n# Preis {#fee}\n\nText.\n", set()),
    ("# Umfang {#scope}\n\nText.\n", {"translation-hierarchy-mismatch"}),
    ("# Preis {#fee}\n\nText.\n\n# Umfang {#scope}\n\nText.\n", {"translation-anchor-mismatch"}),
])
def test_a_translation_has_the_sections_of_the_document(german, rules):
    body = "# Scope {#scope}\n\nText.\n\n# Fee {#fee}\n\nText.\n"
    document = parse(f"---\ntitle: T\n{_PAIR}---\n\n{body}", filename="t.lgd")
    assert validate(document, resolve={"de.lgd": _GERMAN + german}.get).rules() == rules

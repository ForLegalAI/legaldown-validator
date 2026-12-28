"""Assembling a template (§T7): what the conformance corpus does not hold, and the Python API around it."""
from __future__ import annotations

import datetime
from pathlib import Path

import pytest

from legaldown import FrontmatterError, Template, file_loader, load_template, parse, parse_template, validate

FRONT = """---
title: T
parties:
  - id: acme
    type: legal_entity
    legal_name: Acme
questions:
  vat:
    type: boolean
    default: "false"
  forum:
    type: choice
    choices:
      courts: Courts
      panel: Panel
  fee:
    type: money
---

"""


def _template(body: str, files: dict[str, str] | None = None, front: str = FRONT, **options) -> Template:
    return parse_template(front + body, resolve=(files or {}).get, **options)


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are not available")


def _body(result) -> str:
    assert result.ok, result.diagnostics
    return result.output.split("---\n", 2)[2].lstrip("\n")


def _rules(diagnostics) -> list[tuple[str, str]]:
    return [(each.rule, each.level) for each in diagnostics]


# ── What is written ───────────────────────────────────────────────


def test_a_draft_is_a_document_with_the_answers_in_place():
    result = _template(
        "# A {#a}\n\nPay {{placeholder: fee}} {{choose: vat, true=plus, false=without}} VAT.\n\n"
        "# Courts {#c when=forum:courts}\n\nx\n\n# Panel {#c when=forum:panel}\n\ny\n\nSee {{ref: c}}.\n"
    ).form({"fee": "48000.00 EUR", "forum": "panel"}).assemble()
    assert _body(result) == (
        "# A {#a}\n\nPay {{money: 48000.00 EUR}} without VAT.\n\n# Panel {#c}\n\ny\n\nSee {{ref: c}}.\n"
    )
    assert "questions:" not in result.output and not result.output_failed
    assert not validate(parse(result.output)).index.is_template


def test_an_unanswered_value_question_leaves_its_blank():
    form = _template("# A {#a}\n\nPay {{placeholder: fee, currency=EUR}}.\n").form()
    assert (form.ready, form.complete) == (True, False)
    assert "{{placeholder: fee, type=money, currency=EUR}}" in _body(form.assemble())


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
@pytest.mark.parametrize("mark", ["", "\ufeff"])
def test_line_endings_and_a_byte_order_mark_stay(ending, mark):
    text = mark + (FRONT + "# A {#a}\n\nOne {{placeholder: name}}.\n\n- x {when=vat}\n- y\n").replace("\n", ending)
    result = parse_template(text).form({"name": "Ann"}).assemble()
    assert result.ok and result.output.startswith(mark + "---" + ending)
    assert result.output.endswith(ending.join(["", "One Ann.", "", "- y", ""]))
    assert ending == "\n" or "\n" not in result.output.replace("\r\n", "")


def test_a_program_may_give_a_boolean_an_integer_and_a_date():
    template = _template("# A {#a}\n\nNo. {{placeholder: number}} {{placeholder: d, type=date}} {{choose: vat, true=yes, false=no}}\n")
    result = template.form({"number": 5, "d": datetime.date(2026, 3, 1), "vat": True}).assemble()
    assert _body(result) == "# A {#a}\n\nNo. 5 {{date: 2026-03-01}} yes\n"


# ── What stops it ─────────────────────────────────────────────────


def test_a_template_with_an_error_is_not_assembled():
    template = _template("# A {#a}\n\n{{ref: nowhere}} {{placeholder: name}}\n")
    assert _rules(template.problems) == [("ref-broken", "error")]
    form = template.form({"name": "Ann"})
    assert not form.ready
    result = form.assemble()
    assert (result.output, result.files, _rules(result.diagnostics)) == ("", {}, [("ref-broken", "error")])


def test_an_unanswered_decision_stops_assembly_and_a_default_answers_it():
    template = _template("# A {#a when=forum:courts}\n\nx\n\n# B {#b when=vat}\n\ny\n\n# C {#c}\n\nz\n")
    form = template.form()
    assert [each.id for each in form.blocking] == ["forum"] and not form.ready
    assert not form.assemble().ok and form.assemble().output == ""
    assert _body(template.form({"forum": "panel"}).assemble()) == "# C {#c}\n\nz\n"


@pytest.mark.parametrize(("question", "answer"), [
    ("vat", "yes"), ("forum", "Courts"), ("fee", "5000"), ("fee", "5,000 EUR"), ("fee", ["5 EUR"]), ("fee", 5.5),
])
def test_an_answer_that_is_not_valid_is_an_error(question, answer):
    template = _template("# A {#a when=forum:courts}\n\nx\n\n# B {#b when=vat}\n\nPay {{placeholder: fee}}.\n")
    answers = {"vat": "true", "forum": "courts", "fee": "5 EUR", question: answer}
    form = template.form(answers)
    assert not form.ready and "answer-invalid" in {each.rule for each in form.diagnostics}
    assert form.problem(question)
    assert not form.assemble().ok


def test_an_answer_to_no_question_is_a_warning():
    form = _template("# A {#a}\n\n{{placeholder: name}}\n").form({"name": "Ann", "nmae": "Ann"})
    assert _rules(form.diagnostics) == [("answer-unknown", "warning")] and form.ready


def test_unreadable_frontmatter_raises():
    with pytest.raises(FrontmatterError):
        parse_template("---\ntitle: [x\n---\n\n# A\n")


# ── Its files ─────────────────────────────────────────────────────


def test_an_included_file_is_assembled_and_stays_a_file():
    files = {"part.lgd": "Fee {{placeholder: fee}}.\n"}
    result = _template("# A {#a}\n\n{{include: part.lgd}}\n", files).form({"fee": "5 EUR"}).assemble()
    assert _body(result) == "# A {#a}\n\n{{include: part.lgd}}\n"
    assert result.files == {"part.lgd": "Fee {{money: 5 EUR}}.\n"}


def test_a_file_that_only_an_absent_unit_includes_is_not_given():
    files = {"part.lgd": "Text.\n"}
    template = _template("# A {#a}\n\nx\n\n# B {#b when=vat}\n\n{{include: part.lgd}}\n", files)
    assert template.form().assemble().files == {}
    assert template.form({"vat": "true"}).assemble().files == {"part.lgd": "Text.\n"}


def test_an_included_file_includes_no_file():
    files = {"part.lgd": "{{include: other.lgd}}\n", "other.lgd": "x\n"}
    assert "include-nested" in {each.rule for each in _template("# A {#a}\n\n{{include: part.lgd}}\n", files).problems}


def test_a_file_that_is_not_read_stops_assembly():
    [problem] = parse_template(FRONT + "# A {#a}\n\n{{include: part.lgd}}\n").problems
    assert (problem.rule, problem.line) == ("check-not-performed", 22)


_AMENDS = FRONT.replace("parties:", "amends:\n  title: Old\n  file: old.lgd\nparties:", 1) + "# A {#a}\n\nx {when=vat}\n\ny\n"


def _assembles_as_checked(template: Template) -> None:
    """The template is assembled, and its document has the one Warning it has itself."""
    result = template.form({"vat": "true"}).assemble()
    assert result.ok and not result.output_failed, result.diagnostics
    assert _rules(result.diagnostics) == [("check-not-performed", "warning")]
    assert result.diagnostics[0].message == template.validation.diagnostics[0].message


def test_an_earlier_document_that_nobody_looks_for_is_not_missing():
    """#162: what is not known of the template's file is not known of the document's (§17.2)."""
    _assembles_as_checked(parse_template(_AMENDS))


def test_an_earlier_document_that_a_link_takes_out_of_the_folder_is_not_missing(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "t.lgd").write_text(_AMENDS, encoding="utf-8")
    (tmp_path / "old.lgd").write_text("# O\n\nx\n", encoding="utf-8")
    _link(tmp_path / "in" / "old.lgd", tmp_path / "old.lgd")
    _assembles_as_checked(load_template(tmp_path / "in" / "t.lgd"))
    [problem] = load_template(tmp_path / "in" / "t.lgd", document_root=tmp_path / "in").problems
    assert problem.rule == "path-outside-root"


def test_an_earlier_document_that_is_looked_for_and_not_there_is_an_error(tmp_path):
    (tmp_path / "t.lgd").write_text(_AMENDS, encoding="utf-8")
    for template in (parse_template(_AMENDS, resolve=lambda path: None), load_template(tmp_path / "t.lgd")):
        assert _rules(template.problems) == [("amends-file-missing", "error")]


def test_the_files_are_read_once_from_the_folder_of_the_template(tmp_path):
    (tmp_path / "t.lgd").write_text(FRONT + "# A {#a}\n\n{{include: part.lgd}}\n", encoding="utf-8")
    (tmp_path / "part.lgd").write_text("Hello {{placeholder: name}}.\n", encoding="utf-8")
    template = load_template(tmp_path / "t.lgd")
    (tmp_path / "part.lgd").write_text("Changed.\n", encoding="utf-8")
    assert template.form({"name": "Ann"}).assemble().files == {"part.lgd": "Hello Ann.\n"}


# ── Its translations ──────────────────────────────────────────────

_ENGLISH = """---
title: T
language: en
translations:
  de: de.lgd
questions:
  vat:
    type: boolean
---

# Scope {#scope}

Hi {{placeholder: name}}.

# Tax {#tax when=vat}

VAT.
"""
_GERMAN = _ENGLISH.replace("language: en", "language: de").replace("de: de.lgd", "en: t.lgd").replace("Hi", "Hallo")


def test_the_translations_are_assembled_with_the_same_answers(tmp_path):
    (tmp_path / "t.lgd").write_text(_ENGLISH, encoding="utf-8")
    (tmp_path / "de.lgd").write_text(_GERMAN, encoding="utf-8")
    result = load_template(tmp_path / "t.lgd").form({"vat": "false", "name": "Ann"}).assemble()
    assert result.ok and "Hi Ann." in result.output and "# Tax" not in result.output
    assert list(result.files) == ["de.lgd"]
    assert "Hallo Ann." in result.files["de.lgd"] and "# Tax" not in result.files["de.lgd"]


def test_a_translation_that_is_not_there_stops_assembly():
    template = parse_template(_ENGLISH, resolve=lambda path: None)
    assert "check-not-performed" in {each.rule for each in template.problems}
    assert not template.form({"vat": "true"}).assemble().ok


def test_a_translation_with_an_error_stops_assembly():
    template = parse_template(_ENGLISH, resolve={"de.lgd": _GERMAN + "\n{{ref: nowhere}}\n"}.get)
    assert ("ref-broken", "de.lgd") in {(each.rule, each.file) for each in template.problems}


_LINKED = "---\ntitle: T\nlanguage: {}\ntranslations:\n  {}: {}\n---\n\n# A\n\n"


def _automatic(result) -> list[str]:
    """The files with a heading without an identifier, a Warning of each linked document's check."""
    assert result.ok, result.diagnostics
    return [d.file for d in result.diagnostics if d.rule == "translation-authoritative-absent"]


@pytest.mark.parametrize("name", ["t.lgd", "./t:v2.lgd"])
@pytest.mark.parametrize("has_path", [False, True])
def test_a_finding_in_the_template_that_its_translation_repeats_is_reported_once(name, has_path):
    # The translation names the template by its path, not as the template's own findings do.
    own = name.removeprefix("./") if has_path else ""
    template = parse_template(
        _LINKED.format("en", "cs", "cs.lgd"), resolve={"cs.lgd": _LINKED.format("cs", "en", name)}.get,
        path=f"docs/{own}" if own else None,
    )
    assert _automatic(template.form().assemble()) == [own, "cs.lgd"]


@pytest.mark.parametrize("included", [False, True])
def test_a_finding_that_a_translation_in_another_folder_repeats_is_reported_once(tmp_path, included):
    for own, other in (("en", "cs"), ("cs", "en")):
        text = _LINKED.format(own, other, f"../{other}/t.lgd")
        (tmp_path / own).mkdir()
        (tmp_path / own / "t.lgd").write_text(text.replace("# A", "{{include: p.lgd}}") if included else text, encoding="utf-8")
        (tmp_path / own / "p.lgd").write_text("# A\n", encoding="utf-8")
    name = "p.lgd" if included else "t.lgd"
    result = load_template(tmp_path / "en" / "t.lgd", document_root=tmp_path).form().assemble()
    assert _automatic(result) == [name, f"../cs/{name}"]


def test_a_finding_that_only_the_translation_has_names_the_file_as_the_result_does(tmp_path):
    for own, other, heading in (("en", "cs", "# A"), ("cs", "en", "# A {#a}")):
        text = _LINKED.format(own, other, f"../{other}/t.lgd").replace("# A", "{{include: p.lgd}}")
        (tmp_path / own).mkdir()
        (tmp_path / own / "t.lgd").write_text(
            text.replace("language: en\n", "language: en\nauthoritative: en\n"), encoding="utf-8")
        (tmp_path / own / "p.lgd").write_text(heading + "\n", encoding="utf-8")
    result = load_template(tmp_path / "en" / "t.lgd", document_root=tmp_path).form().assemble()
    assert _automatic(result) == ["p.lgd"] and "p.lgd" in result.files


def test_a_finding_that_a_translation_repeats_of_a_linked_template_is_reported_once(tmp_path):
    (tmp_path / "t.lgd").write_text(_LINKED.format("en", "cs", "cs.lgd"), encoding="utf-8")
    (tmp_path / "cs.lgd").write_text(_LINKED.format("cs", "en", "t.lgd"), encoding="utf-8")
    _link(tmp_path / "l.lgd", tmp_path / "t.lgd")
    assert _automatic(load_template(tmp_path / "l.lgd").form().assemble()) == ["l.lgd", "cs.lgd"]


def test_a_finding_in_a_translation_that_links_itself_by_mistake_keeps_its_file():
    template = parse_template(_LINKED.format("en", "cs", "cs.lgd"), resolve={"cs.lgd": _LINKED.format("cs", "en", "cs.lgd")}.get)
    assert _automatic(template.form().assemble()) == ["", "cs.lgd"]


# ── The answers it was given stay out of the source ───────────────


@pytest.mark.parametrize("answer", [
    "{{ref: nowhere}}", "<!-- x", "> [!DRAFTING]", "{#id when=vat}", "`code", "a | b", "a\nb", "a\x1b", "", " a",
])
def test_an_answer_with_a_character_that_is_not_allowed_is_invalid(answer):
    form = _template("# A {#a}\n\nHi {{placeholder: name}}.\n").form({"name": answer})
    assert _rules(form.diagnostics) == [("answer-invalid", "error")] and not form.ready


@pytest.mark.parametrize("answer", [
    "# Heading", "- item", "+ item", "**bold**", "*a*", "_a_", "[a](b)", "[a]: b", "1. x", "1) x", "---", "***", "===",
    "&amp;", "https://example.com", "* * *", "![x](y.png)", "~~~", "~~a~~", "$1$", "a ^b^", '"T"', "Smith & Co.",
])
@pytest.mark.parametrize("place", ["{}", "Hi {}.", "- {}", "> {}", "| a |\n|---|\n| {} |", "**{}**", "x{}y"])
def test_an_answer_is_text_wherever_it_is_inserted(place, answer):
    """§T7.4: an answer never becomes structure, and the assembled document has no Error."""
    body = "# A {#a}\n\n" + place.format("{{placeholder: name}}") + "\n"
    form = _template(body).form({"name": answer})
    result = form.assemble()
    assert form.ready and result.ok and not result.output_failed, result.diagnostics
    plain = _template(body).form({"name": "Ann"}).assemble()
    kinds = [[block.kind for block in section.blocks] for section in parse(result.output).sections]
    assert kinds == [[block.kind for block in section.blocks] for section in parse(plain.output).sections]
    assert not validate(parse(result.output)).index.is_template


def test_file_loader_reads_only_below_its_folder(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.lgd").write_text("a", encoding="utf-8")
    (tmp_path / "b.lgd").write_text("b", encoding="utf-8")
    read = file_loader(tmp_path / "in")
    assert (read("a.lgd"), read("../b.lgd"), read("none.lgd")) == ("a", None, None)
    assert file_loader(tmp_path / "in", root=tmp_path)("../b.lgd") == "b"

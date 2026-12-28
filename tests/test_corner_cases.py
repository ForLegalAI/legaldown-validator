"""Rare forms that were once read, reported or written wrongly, one test each."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest
import yaml

from legaldown import Document, load, load_template, parse, parse_template, serialize, validate
from legaldown.answers import load_answers
from legaldown.cli import EXIT_DIAGNOSTICS, EXIT_ERROR, main

FRONT = "---\ntitle: T\n---\n\n"
QUESTION = "---\ntitle: T\nquestions:\n  q:\n    type: boolean\n---\n\n"
SECTION = "# A {#a}\n\n"


def _files(folder, files):
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())


def _found(folder, body, files=None, fields="", **options):
    """The rules, with their files and lines, reported of a document with *body* and *files* beside it."""
    _files(folder / "doc", {"main.lgd": f"---\ntitle: T\n{fields}---\n\n{body}", **(files or {})})
    result = validate(load(folder / "doc" / "main.lgd"), **options)
    return [(d.rule, os.path.basename(d.file or ""), d.line) for d in result.diagnostics]


def _rules(text, **options):
    return [d.rule for d in validate(parse(text), **options).diagnostics]


# ── Writing ──────────────────────────────────────────────────────────────────

LOST = QUESTION + "# A {#a when=q}\n\nx\n\n# B {#b}\n\n> [!DRAFTING]\n> note\nThe fee is due.\n"


@pytest.mark.parametrize("again", [
    lambda document: parse(serialize(document)),
    lambda document: Document.from_dict(document.to_dict()),
    lambda document: parse(serialize(Document.from_dict(document.to_dict()))),
])
def test_a_clause_under_a_drafting_note_is_not_taken_into_it(again):
    """Taken into the note, it would leave the document with it, unreported."""
    document = again(parse(LOST))
    assert "drafting-note-invalid" in [d.rule for d in validate(document).diagnostics]
    result = parse_template(serialize(document)).form({"q": True}).assemble()
    assert not result.ok and result.output == ""


def test_a_drafting_note_with_no_such_line_is_written_as_before():
    text = FRONT + SECTION + "> [!DRAFTING]\n> note\n> more\n\ntext\n"
    assert serialize(parse(text)).endswith("> [!DRAFTING]\n> note\n> more\n\ntext\n")
    quote = FRONT + SECTION + "> a\nb\n"  # any other quote is written with every ``>``
    assert serialize(parse(quote)).endswith("> a\n> b\n")


def test_a_line_of_a_note_that_reads_like_the_clause_under_it_stays_in_the_note():
    note = "> [!DRAFTING]\n> # When to use\n> Delete this clause.\n> Ask a partner first.\nDelete this clause.\n"
    text = FRONT + SECTION + note + "\nThe fee is due.\n"
    assert serialize(parse(text)) == text
    assert _rules(text) == ["drafting-note-invalid"]


def test_a_drafting_note_changed_in_code_stays_one_note():
    document = parse(LOST)
    note = document.sections[1].blocks[0]
    note.text = "[!DRAFTING]\n# Heading\nclause\nmore"
    again = parse(serialize(document)).sections[1].blocks
    assert [(block.kind, block.text) for block in again] == [("quote", note.text)]


def test_the_space_at_the_end_of_the_frontmatter_s_last_text_is_kept():
    document = parse('---\ntitle: "x\u00a0"\n---\n\n# A\n')
    assert document.metadata.title == "x\u00a0" == parse(serialize(document)).metadata.title


def test_a_directive_in_the_frontmatter_is_written_in_quotation_marks():
    text = '---\ntitle: "Lease {{placeholder:x}}"\n---\n\n# A\n\nx\n'
    assert 'title: \'Lease {{placeholder:x}}\'\n' in serialize(parse(text))
    assert _rules(text, final=True) == ["placeholder-unfilled"] == _rules(serialize(parse(text)), final=True)


# ── Assembly ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_a_condition_on_a_line_of_its_own_goes_with_that_line(ending):
    text = (QUESTION + SECTION + "Text here\n{when=q}\n\nNext.\n").replace("\n", ending)
    result = parse_template(text).form({"q": True}).assemble()
    assert result.ok and result.output.endswith(f"Text here{ending}{ending}Next.{ending}")
    assert result.output.count("\n") == result.output.count(ending)


def test_a_translation_in_a_folder_beside_the_template_s(tmp_path):
    for one, other in (("en", "cs"), ("cs", "en")):
        _files(tmp_path, {f"{one}/t.lgd": f"---\ntitle: T\nlanguage: {one}\nauthoritative: en\ntranslations:\n"
                          f"  {other}: ../{other}/t.lgd\nquestions:\n  q:\n    type: boolean\n---\n\n"
                          "# A {#a}\n\nx\n\n# B {#b when=q}\n\ny\n"})
    result = load_template(tmp_path / "en" / "t.lgd", document_root=tmp_path).form({"q": False}).assemble()
    assert not result.output_failed and result.ok, result.diagnostics
    assert "# B" not in result.output and "# B" not in result.files["../cs/t.lgd"]


def test_a_space_beside_the_placeholder_of_a_date_of_birth():
    fields = '---\ntitle: T\nparties:\n  - id: p\n    type: natural_person\n    full_name: X\n    address: Y\n' \
             '    date_of_birth: "{{{{placeholder: dob, type=date}}}}{}"\n---\n\n# A\n\n{{{{party: p}}}}\n'
    assert "date-of-birth-invalid" in _rules(fields.format(" "))
    good = parse_template(fields.format(""))
    assert "date-of-birth-invalid" not in [d.rule for d in good.validation.diagnostics]
    assert not good.form({"dob": "1985-03-15"}).assemble().output_failed


def test_an_attachment_entry_whose_dash_is_on_a_line_of_its_own():
    fields = "---\ntitle: T\nquestions:\n  q:\n    type: boolean\nattachments:\n  -{}id: a\n    title: A\n" \
             "    file: a.pdf\n    when: q\n---\n\n# A {{#a1}}\n\n{{{{attach: a}}}} {{when=q}}\n\ny\n"
    assert "question-invalid" in _rules(fields.format("\n    "))
    assert "question-invalid" not in _rules(fields.format(" "))


# ── Reading ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("line", "title"), [
    ("title:\tT", "T"), ("title: a\tb", "a\tb"), ("title: T\t# comment", "T"), ("title: T\t", "T"),
    ("title: T\n\t\nx: y", "T"), ("title: 'T'\t", "T"), ("title: a\u2028b", "a\u2028b"), ("title: a\x85b", "a\x85b"),
    ('title: "a\u2029b"', "a\u2029b"), ("title: >-\t\n  a\n  b", "a b"),
    ("title: \ue000\u2028\\uE001", "\ue000\u2028\\uE001"),
])
def test_frontmatter_is_yaml_1_2(line, title):
    """A tab may stand between the parts of a line, and U+2028 and the like end no line."""
    document = parse(f"---\n{line}\n---\n\n# A\n\nx\n")
    assert document.metadata.title == title
    assert parse(serialize(document)).metadata.title == title


@pytest.mark.parametrize("text", ["\ttitle: T", "title: T\n\tlanguage: en", "parties:\n\t- id: a", "a:\n\tb: c", "-\t- a\n\t- b", "title: v\n\t\n  w"])
def test_a_tab_is_no_indentation_in_frontmatter(text):
    assert _rules_kept(f"---\n{text}\n---\n\n# A\n\nx\n") == ["frontmatter-invalid-yaml"]


@pytest.mark.parametrize("used", [
    "".join(map(chr, range(0xE000, 0xF900))), " ".join(f"{code:x}" for code in range(0xE000, 0xF900)),
])
def test_frontmatter_with_every_character_for_private_use(used):
    assert parse(f"---\ntitle: a\x85b\nnote: {used}\n---\n\n# A\n").metadata.title == "a\x85b"


def _rules_kept(text):
    return [d.rule for d in validate(parse(text, on_frontmatter_error="keep")).diagnostics]


@pytest.mark.parametrize("marker", ["{#b }", "{#b\u00a0when=q}", "{#b  when=q\u2003}"])
def test_only_spaces_and_tabs_between_its_parts_make_a_marker(marker):
    def placed(marker):
        return [m.identifier for m in validate(parse(QUESTION + f"# A {{#a}}\n\nText {marker}\n")).index.placed_markers]

    assert "b" in placed("{#b \t when=q}")
    assert "b" not in placed(marker)


@pytest.mark.parametrize("marker", ["{#b<!-- c -->}", "{#b <!-- c --> }", "{#b<!-- c -->when=q}", "{#b when=q<!-- c -->}"])
def test_a_comment_in_a_marker_is_none_of_its_text(marker):
    text = QUESTION + f"# A {{#a}}\n\nText {marker}\n"
    assert set(_rules(text)) <= {"question-unused"}
    assert "b" in [m.identifier for m in validate(parse(text)).index.placed_markers]


def test_what_a_list_too_deep_to_read_holds_is_filled_in_where_it_stands():
    marks = "".join("  " * depth + "- a\n" for depth in range(66))
    deep = "  " * 66
    text = QUESTION + SECTION + marks + f"\n{deep}one two\n\n{deep}see {{{{placeholder: who}}}} there {{{{ref: nowhere}}}}\n"
    assert [d.line for d in validate(parse(text)).diagnostics if d.rule == "ref-broken"] == [text.count("\n")]
    text = text.replace(" {{ref: nowhere}}", "")
    result = parse_template(text).form({"who": "Ann"}).assemble()
    assert result.ok and result.output.endswith(f"\n{deep}one two\n\n{deep}see Ann there\n")


# ── The files of a document ──────────────────────────────────────────────────

ATTACHMENT = "attachments:\n  - id: s\n    title: S\n    file: {}\n{}"


def test_the_extension_of_a_file_in_capitals(tmp_path):
    bad = {"S.LGD": "## P\n\n{{ref: nowhere}}\n"}
    fields = ATTACHMENT.format("S.LGD", "")
    assert _found(tmp_path / "1", SECTION + "{{attach: s}}\n", bad, fields) == [("ref-broken", "S.LGD", 3)]
    assert _found(tmp_path / "2", SECTION + "{{include: S.LGD}}\n", bad) == [("ref-broken", "S.LGD", 3)]


def test_a_file_that_is_not_utf_8_is_missing(tmp_path):
    found = _found(tmp_path, SECTION + "{{include: p.lgd}}\n", {"p.lgd": "## B\n\ncafé\n".encode("latin-1")})
    assert ("include-file-missing", "main.lgd", 7) in found


def test_an_earlier_document_that_is_no_legaldown_file_is_only_missing(tmp_path):
    fields = "amends:\n  title: O\n  file: o.pdf\n"
    assert _found(tmp_path, SECTION + "x\n", fields=fields) == [("amends-file-missing", "main.lgd", 5)]


def test_a_reference_that_no_file_can_settle_is_reported_beside_an_unread_one(tmp_path):
    found = _found(tmp_path, SECTION + "{{include: ../x.lgd}}\n\n# B\n\n{{ref:}} {{ref: Bad Id}} {{ref: fine}} {{term:}}\n")
    assert sorted(rule for rule, *_ in found) == ["check-not-performed", "ref-broken", "ref-broken", "term-undefined"]


def test_a_fragment_included_twice_with_text_after_it(tmp_path):
    found = _found(tmp_path, SECTION + "{{include: p.lgd}}\n\n{{include: p.lgd}}\n\ntext after\n", {"p.lgd": "## B\n\nx\n"})
    assert sorted(rule for rule, *_ in found) == ["fragment-repeated", "include-text-after"]


def test_a_default_whose_placeholders_may_be_in_an_unread_file(tmp_path):
    fields = "questions:\n  fee:\n    type: money\n    default: 500\n"
    found = _found(tmp_path, SECTION + "{{include: ../p.lgd}}\n", {"../p.lgd": "## B\n\n{{placeholder: fee, currency=EUR}}\n"}, fields)
    assert [rule for rule, *_ in found] == ["check-not-performed"]


ALTERNATIVES = """
# A {#a}

t

# B {#a when=q}

"T" {{def: t}} and "T" {{def: t}} {{term: t}} {#p when=q}

# C {#c when=q}

t

# D {#c when=q}

t

# E {#e when=!q}

t

# F {#e when=q}

{{ref: e}} {{ref: c}}
"""


@pytest.mark.parametrize("fields", ["questions: [x]\n", "questions:\n  q: x\n", "@x\n"])
def test_collisions_that_no_questions_could_undo_are_reported(fields):
    found = [rule for rule in _rules_kept(f"---\ntitle: T\n{fields}---\n{ALTERNATIVES}")
             if rule not in ("metadata-form-invalid", "question-invalid", "frontmatter-invalid-yaml")]
    assert sorted(found) == ["anchor-duplicate", "anchor-duplicate", "def-duplicate-id"]


@pytest.mark.parametrize(("entry", "rules"), [
    ("id: [a1]\n    title: T\n    file: x.pdf", ["metadata-form-invalid", "term-undefined"]),
    ('id: "{{placeholder: p}}"\n    title: T\n    file: x.pdf', ["placeholder-in-structural-field", "term-undefined"]),
    ("id: a1\n    title: T\n    file: [a.lgd]", ["attachment-unreferenced", "metadata-form-invalid"]),
])
def test_what_an_attachment_s_file_may_declare_depends_on_its_file(tmp_path, entry, rules):
    fields = f"attachments:\n  - {entry}\n"
    found = _found(tmp_path, SECTION + "{{term: nope}} {{ref: nope}}\n", {"x.pdf": "x"}, fields)
    assert sorted({rule for rule, *_ in found} - {"attachment-unreferenced"}) == [r for r in rules if r != "attachment-unreferenced"]


def test_nothing_is_called_unused_where_a_file_is_not_named():
    text = "---\ntitle: T\nquestions:\n  q:\n    type: boolean\n  m:\n    type: money\n    default: 500\nattachments: x\n---\n\n" \
           '# A {#a}\n\n"T" {{def: t}} {{term: u}}\n\n# B {#b when=q}\n\nx\n\n# C\n\n{{ref: b}}\n'
    assert _rules(text) == ["metadata-form-invalid"]


@pytest.mark.parametrize(("kind", "default", "wrong"), [("duration", "0", True), ("duration", "1.5", False), ("money", "500", False)])
def test_a_default_that_no_placeholder_could_make_right(tmp_path, kind, default, wrong):
    fields = f"questions:\n  x:\n    type: {kind}\n    default: {default}\n"
    found = _found(tmp_path, SECTION + "{{include: ../p.lgd}}\n", {"../p.lgd": "## B\n\nx\n"}, fields)
    assert ("question-invalid" in [rule for rule, *_ in found]) == wrong


def test_questions_of_the_wrong_form_leave_their_uses_unjudged():
    assert _rules("---\ntitle: T\nquestions: text\n---\n\n# A\n\nx {when=d}\n\n{{choose: c, a=1}}\n") == ["metadata-form-invalid"]


def test_a_fragment_that_is_for_no_template_is_not_checked_as_one():
    text = "## A\n\n> [!DRAFTING]\n> note\n\nx {{choose: q, true=a, false=b}}\n"
    found = validate(parse(text), fragment=True, template=False).diagnostics
    assert "template-fragment-invalid" not in [d.rule for d in found]


# ── The index ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("more", "shown"), [
    ("    number: A\n", "A"), ("    number: |\n      A\n", "A"), ("", "S"), ("    number: [1]\n", "S"),
])
def test_an_attachment_is_shown_by_its_number_or_else_its_title(more, shown):
    text = f"---\ntitle: T\n{ATTACHMENT.format('s.pdf', more)}---\n\n# A\n\n{{{{attach: s}}}}\n"
    assert validate(parse(text)).index.attachment_lookup == {"s": shown}


def test_a_marker_directly_after_a_reference_is_in_the_index():
    text = FRONT + SECTION + "See {{ref: a}} {#p2}\n\nSee {{ref: a}}. {#p3}\n\n{{ref: a}} {#p4}\n"
    index = validate(parse(text)).index
    assert [(marker.identifier, marker.source) for marker in index.placed_markers] == [
        ("p2", "{#p2}"), ("p3", "{#p3}"), ("p4", "{#p4}"),
    ]


@pytest.mark.parametrize(("body", "expected"), [
    ('"Foo" {{def: foo}} {#fx}', ("fx", "", "{#fx}")),
    ('"Foo" {{def:}} {#fx}', ("fx", "", "{#fx}")),
    ('"Foo" {{def: foo}}{when=q}', ("", "q", "{when=q}")),
    ('"Foo" {{def: foo}}\n{#fx when=q}', ("fx", "q", "{#fx when=q}")),
    ('"Foo" {{def: foo}} <!-- c --> {#fx} <!-- d -->', ("fx", "", "{#fx}")),
    ('"Foo" {{def: foo}} means x. {#fx}', ("fx", "", "{#fx}")),
    ('"Foo" {{def: foo}} {#a} {#b}', None),
    ("{#fx}", None),
])
def test_a_marker_directly_after_a_definition_is_in_the_index(body, expected):
    # #161: the definition block's text is then only the marker, which the paragraph's is not.
    document = parse(QUESTION + SECTION + body + "\n\n- {#no}\n- z {#z}\n")
    *placed, last = validate(document).index.placed_markers
    assert [(m.identifier, m.condition, m.source) for m in placed] == ([expected] if expected else [])
    for marker in placed:
        text = document.sections[0].blocks[marker.block].text
        assert (marker.field, marker.line) == ("text", document.line_of(0, marker.block) + body.count("\n"))
        assert text[marker.offset:].startswith(marker.source) and text.count(marker.source) == 1
    assert (last.identifier, last.item) == ("z", 1)


def test_a_condition_directly_after_a_definition_in_the_preamble_is_in_the_index():
    text = QUESTION + '"Foo" {{def: foo}} {when=q}\n\n"Bar" {{def: bar}} {#no}\n\n# A\n\nx\n'
    [marker] = validate(parse(text)).index.placed_markers
    assert (marker.section, marker.block, marker.offset, marker.condition) == (None, 0, 0, "q")


# ── The command line ─────────────────────────────────────────────────────────

TEMPLATE = QUESTION + SECTION + "x {when=q}\n\ny\n\n{{include: p.lgd}}\n"


@pytest.fixture
def template(tmp_path):
    _files(tmp_path, {"t/main.lgd": TEMPLATE, "t/p.lgd": "## B {#b}\n\nz\n", "a.yaml": "q: true\n"})
    return tmp_path


def test_a_folder_holds_files_with_any_case_of_the_extension(tmp_path, capsys):
    _files(tmp_path, {"UP.LGD": FRONT + "# A\n\n{{ref: zz}}\n"})
    assert main(["validate", str(tmp_path)]) == EXIT_DIAGNOSTICS
    assert "UP.LGD" in capsys.readouterr().out


@pytest.mark.parametrize("extra", [[], ["-o", "out"]])
def test_the_answers_are_not_saved_over_a_file_of_the_template(template, capsys, extra):
    part = template / "t" / "p.lgd"
    extra = [str(template / each) if each == "out" else each for each in extra]
    code = main(["assemble", str(template / "t/main.lgd"), "--answers", str(template / "a.yaml"), "--save-answers", str(part), *extra])
    assert code == EXIT_ERROR and "p.lgd" in capsys.readouterr().err
    assert part.read_text() == "## B {#b}\n\nz\n" and not (template / "out").exists()


@pytest.mark.parametrize("name", ["q.lgd", "pic.png", "lo_go.png"])
def test_the_answers_are_saved_only_over_answers(template, capsys, name):
    """These files are named where no file may be, so that nothing looks for them."""
    held = b"# Only headings {#o}\n" if name == "q.lgd" else b"\x89PNG"
    _files(template, {f"t/{name}": held, "t/p.lgd": "## B ![x](pic.png)\n\n{{include: q.lgd}}\n\n![x](lo\\_go.png)\n"})
    code = main(["assemble", str(template / "t/main.lgd"), "--answers", str(template / "a.yaml"), "--save-answers", str(template / "t" / name)])
    assert code == EXIT_ERROR and "would be overwritten" in capsys.readouterr().err
    assert (template / "t" / name).read_bytes() == held


def test_the_output_does_not_replace_the_answers(template, capsys):
    _files(template, {"out/main.lgd": "q: true\n"})
    code = main(["assemble", str(template / "t/main.lgd"), "--answers", str(template / "out/main.lgd"), "-o", str(template / "out")])
    assert code == EXIT_ERROR and "the answers" in capsys.readouterr().err
    assert (template / "out/main.lgd").read_text() == "q: true\n"


def test_the_answers_are_not_saved_over_what_assembly_writes(template, capsys):
    out = template / "out"
    code = main(["assemble", str(template / "t/main.lgd"), "--answers", str(template / "a.yaml"),
                 "--save-answers", str(out / "main.lgd"), "-o", str(out)])
    assert code == EXIT_ERROR and "--save-answers" in capsys.readouterr().err


def test_the_answers_are_not_saved_over_a_file_when_the_template_cannot_be_read(template, capsys):
    (template / "t" / "main.lgd").write_text("---\ntitle: [\n---\n")
    part = template / "t" / "p.lgd"
    assert main(["assemble", str(template / "t/main.lgd"), "--answers", str(template / "a.yaml"),
                 "--save-answers", str(part)]) == EXIT_DIAGNOSTICS
    assert part.read_text() == "## B {#b}\n\nz\n"
    assert yaml.safe_load((template / "a.yaml").read_text()) == {"q": True}


def test_the_output_does_not_replace_a_file_the_template_names(template, capsys):
    _files(template, {"t/out/p.lgd": "## B {#b}\n\nz\n", "t/main.lgd": TEMPLATE.replace("p.lgd", "out/p.lgd")})
    (template / "t/out/out").symlink_to(template / "t/out")
    code = main(["assemble", str(template / "t/main.lgd"), "--answers", str(template / "a.yaml"), "-o", str(template / "t/out")])
    assert code == EXIT_ERROR and "would overwrite" in capsys.readouterr().err
    assert (template / "t/out/p.lgd").read_text() == "## B {#b}\n\nz\n"
    assert not (template / "t/out/main.lgd").exists()


def test_saved_answers_are_read_back_as_they_were(template):
    template_path, given, saved = template / "t/main.lgd", template / "a.yaml", template / "saved.yaml"
    given.write_text("q: true\nwho: \"a\\u2028b\"\nother: \"{{x:y}}\"\n", encoding="utf-8")
    main(["assemble", str(template_path), "--answers", str(given), "--save-answers", str(saved)])
    assert load_answers(saved) == load_answers(given)


@pytest.mark.parametrize("extra", [[], ["--format", "json"]])
def test_a_report_with_characters_the_output_cannot_hold(tmp_path, extra):
    _files(tmp_path, {"e.lgd": FRONT + "# A\n\n{{term: 定義}} {{ref: zz}}\n"})
    done = subprocess.run([sys.executable, "-m", "legaldown.cli", "validate", *extra, str(tmp_path / "e.lgd")],
                          capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp1250"}, check=False)
    assert done.returncode == EXIT_DIAGNOSTICS and b"Traceback" not in done.stderr
    assert b"ref-broken" in done.stdout and b"term-undefined" in done.stdout

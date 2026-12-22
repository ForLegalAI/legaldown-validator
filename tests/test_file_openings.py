"""What stands in a file before its first heading, its opening: text of the section the file is used in (§5.7), so that
a condition there is decided by assembly (§15.7.2) as ``validate`` judges it. An attachment file always stands under a
heading, that made of its ``title`` (§12.4); a fragment does where its include is in a section."""
from __future__ import annotations

import random

import pytest

from legaldown import parse, parse_template, validate
from legaldown.validator import combined

_QUESTIONS = (
    "questions:\n  x:\n    type: boolean\n    prompt: X\n  z:\n    type: boolean\n    prompt: Z\n"
    "  c:\n    type: choice\n    prompt: C\n    choices:\n      one: One\n      two: Two\n"
)


def _source(body: str, *files: str, when: str = "", questions: str = _QUESTIONS) -> str:
    entries = "".join(
        f"  - id: file-{n}\n    title: File {n}\n    file: {file}\n" + (f"    when: {when}\n" if when else "")
        for n, file in enumerate(files)
    )
    return "---\ntitle: T\ninclude_signatures: false\n" + questions + (
        "attachments:\n" + entries if files else "") + "---\n\n" + body


def _errors(source: str, files: dict[str, str], **mode) -> list[tuple]:
    return [(d.rule, d.file, d.line) for d in validate(parse(source), resolve=files.get, **mode).diagnostics
            if d.level == "error"]


def _assembled(source: str, files: dict[str, str], answers: dict) -> dict[str, str]:
    """The files of the assembled template, which has no Error and is assembled into documents that have none (§15.7.4)."""
    assert _errors(source, files) == []
    result = parse_template(source, resolve=files.get).form(answers).assemble()
    assert result.ok, result.diagnostics
    assert _errors(result.output, dict(result.files), final=True) == []
    return {"": result.output, **result.files}


@pytest.mark.parametrize("body", ["# One\n", "Text.\n", "# One {when=x}\n"])
@pytest.mark.parametrize(("text", "yes", "no"), [
    ("- a {when=x}\n- b {when=!x}\n", "- a\n", "- b\n"),
    ("1. a\n   - deep {when=x}\n2. b\n", "1. a\n   - deep\n2. b\n", "1. a\n2. b\n"),
    ("- a {#a when=x}\n- b {#a when=!x}\n\nSee {{ref: a}}.\n", "- a {#a}\n\nSee {{ref: a}}.\n",
     "- b {#a}\n\nSee {{ref: a}}.\n"),
    ("A {#a when=x}\n\nB {#b}\n", "A {#a}\n\nB {#b}\n", "\nB {#b}\n"),
    ("A {when=x}\n\nB\n", "A\n\nB\n", "\nB\n"),
    ("- a {when=x}\n\n  more\n\n  - in it\n- b\n", "- a\n\n  more\n\n  - in it\n- b\n", "- b\n"),
])
def test_a_condition_in_the_opening_of_an_attachment_is_decided(body: str, text: str, yes: str, no: str) -> None:
    source, files = _source(body, "a.lgd"), {"a.lgd": text + "\n## End\n"}
    assert not [d for d in validate(parse(source), resolve=files.get).diagnostics if d.rule == "anchor-misplaced"]
    assert _assembled(source, files, {"x": True})["a.lgd"] == yes + "\n## End\n"
    assert _assembled(source, files, {"x": False})["a.lgd"] == no + "\n## End\n"


def test_a_reference_into_an_opening_does_not_need_a_heading_the_answers_keep() -> None:
    """The heading above may be gone from the assembled document: the attachment's own is there."""
    opening = "- item {#item}\n\nSee {{ref: item}}.\n"
    for source, files in (
        (_source("# One {when=x}\n", "b.lgd"), {"b.lgd": opening}),
        (_source("Text.\n", "a.lgd", "b.lgd"), {"a.lgd": "## P {when=x}\n", "b.lgd": opening}),
        (_source("{{ref: item}}\n", "b.lgd"), {"b.lgd": opening}),
    ):
        for answer in (True, False):
            assert _assembled(source, files, {"x": answer})["b.lgd"] == opening


def test_a_question_asked_only_in_an_opening_is_needed() -> None:
    source, files = _source("# One\n", "a.lgd"), {"a.lgd": "- a {when=x}\n  - b {when=z}\n"}
    form = parse_template(source, resolve=files.get).form
    assert [d.rule for d in form({}).assemble().diagnostics if d.level == "error"] == ["answer-missing"]
    assert form({"x": False}).assemble().ok  # b is in an item that is not there
    assert not form({"x": True}).assemble().ok


def test_the_attachments_own_condition_encloses_its_opening() -> None:
    source, files = _source("# One\n", "a.lgd", when="x"), {"a.lgd": "- a {when=!x}\n- b {when=z}\n- c\n"}
    found = [(d.rule, d.file, d.line) for d in validate(parse(source), resolve=files.get).diagnostics]
    assert ("condition-never-true", "a.lgd", 1) in found
    assert "a.lgd" not in _assembled(source, files, {"x": False})
    assert _assembled(source, files, {"x": True, "z": False})["a.lgd"] == "- c\n"


def test_the_preamble_of_the_document_is_as_it_was() -> None:
    """§4.4: a marker there is text, but for the condition of a paragraph."""
    source = _source("- a {when=x}\n\nB {#b when=x}\n\nC {when=x}\n\n# One\n")
    assert [d.line for d in validate(parse(source)).diagnostics if d.rule == "anchor-misplaced"] == [19, 21]
    output = parse_template(source).form({"x": False}).assemble().output
    assert output.endswith("- a {when=x}\n\nB {#b when=x}\n\n# One\n")


@pytest.mark.parametrize("text", ["- a {when=x}\n", "A {#a when=x}\n", "1. a\n   - b {when=x}\n"])
def test_a_fragment_in_a_section_holds_no_condition_in_its_opening(text: str) -> None:
    """§15.3: the condition belongs on the include, and assembly never changes a fragment."""
    files = {"f.lgd": text}
    source = _source("# One\n\n{{include: f.lgd}}\n")
    assert [rule for rule, file, _line in _errors(source, files) if file == "f.lgd"] == ["template-fragment-invalid"]
    assert not parse_template(source, resolve=files.get).form({"x": True}).assemble().ok
    # In the preamble its opening is preamble too, where the marker is text.
    source = _source("{{include: f.lgd}}\n\n# One\n")
    assert _errors(source, files) == []
    assert parse_template(source, resolve=files.get).form({"x": True}).assemble().files["f.lgd"] == text


def test_a_document_that_is_no_template_keeps_no_condition_of_an_opening() -> None:
    """Nothing decides it: its marker goes, as that of one in a section does."""
    source = _source("# One\n\n{{include: f.lgd}}\n\n{{placeholder: n}}\n", "a.lgd", questions="")
    files = {"a.lgd": "- a {when=x}\n\n## S {#s}\n\n- c {when=x}\n", "f.lgd": "- f {when=x}\n"}
    result = parse_template(source, resolve=files.get).form({"n": "N"}).assemble()
    assert dict(result.files) == {"a.lgd": "- a\n\n## S {#s}\n\n- c\n", "f.lgd": "- f\n"}


@pytest.mark.parametrize(("body", "attached", "names"), [
    ("{{include: f.lgd}}\n\nBody {{placeholder: n}}\n", ["f.lgd"], ["f.lgd"]),
    ("{{include: f.lgd}}\n\n# One\n\n{{include: f.lgd}}\n\n{{placeholder: n}}\n", [], ["f.lgd"]),
    ("# One\n\n{{include: f.lgd}}\n\n{{placeholder: n}}\n", ["f.lgd"], ["f.lgd"]),
    ("{{include: outer.lgd}}\n\n# One\n\n{{include: outer.lgd}}\n\n{{placeholder: n}}\n", [], ["f.lgd", "outer.lgd"]),
    ("{{include: outer.lgd}}\n\nBody {{placeholder: n}}\n", ["f.lgd"], ["f.lgd", "outer.lgd"]),
])
def test_a_file_used_in_the_preamble_and_under_a_heading_is_read_as_a_sections(
    body: str, attached: list[str], names: list[str]
) -> None:
    """It is written once: what is text in the one place would be a condition left in the other."""
    files = {"f.lgd": "- a {when=x}\n\nb\n\n- c\n  - d {when=x}\n", "outer.lgd": "o {when=x}\n\n{{include: f.lgd}}\n"}
    source = _source(body, *attached, questions="")
    result = parse_template(source, resolve=files.get).form({"n": "N"}).assemble()
    assert result.ok and sorted(result.files) == names
    assert result.files["f.lgd"] == "- a\n\nb\n\n- c\n  - d\n"
    assert _errors(result.output, dict(result.files), final=True) == []


def test_a_fragment_validated_alone_for_a_template_is_held_to_the_same() -> None:
    document = parse("- P {when=x}\n- B\n\nC {#c when=x}\n\nD {when=x}\n")
    found = [(d.rule, d.level, d.line) for d in validate(document, fragment=True, template=True).diagnostics
             if not d.host_dependent]
    assert found == [("template-fragment-invalid", "error", line) for line in (1, 4, 6)]


def test_an_attachment_file_validated_alone_is_read_the_same() -> None:
    document = parse("- a {#a when=x}\n\nSee {{ref: a}}.\n")
    alone = validate(document, fragment=True, fragment_kind="attachment", template=True)
    assert [d.rule for d in alone.diagnostics if d.rule in ("anchor-misplaced", "ref-broken")] == []
    assert [(m.section, m.identifier, m.condition) for m in alone.index.placed_markers] == [(None, "a", "x")]
    include = validate(document, fragment=True, fragment_kind="include")
    assert "anchor-misplaced" in {d.rule for d in include.diagnostics}


def test_an_insertion_in_an_opening_is_judged_with_its_conditions_decided() -> None:
    """The hazards check assembles the file as assembly does: under a heading, an item that goes takes its lines."""
    text = "- [a {{placeholder: t, type=text}}\n- b {when=x}\n\n]: c\n"
    under = [(rule, line) for rule, file, line in _errors(_source("Text.\n", "a.lgd"), {"a.lgd": text}) if file]
    section = [(rule, line - 2) for rule, file, line in
               _errors(_source("Text.\n", "a.lgd"), {"a.lgd": "## P\n\n" + text}) if file]
    assert under == section


def _random_file(rng: random.Random, prefix: str) -> str:
    """Blocks before and after a heading, with conditions wherever one may stand."""
    count = 0

    def marker(anchor: bool = True) -> str:
        nonlocal count
        count += 1
        parts = [f"#{prefix}{count}"] if anchor and rng.random() < 0.4 else []
        parts += [f"when={rng.choice(['x', '!x', 'z', '!z', 'c:one', 'c:two'])}"] if rng.random() < 0.6 else []
        return f" {{{' '.join(parts)}}}" if parts else ""

    def block() -> str:
        return rng.choice([
            lambda: f"P{marker()}",
            lambda: "\n".join(f"- i{marker()}" + (f"\n  - n{marker()}" if rng.random() < 0.4 else "") for _ in range(3)),
            lambda: f"1. o{marker()}\n\n   more\n2. o{marker()}",
            lambda: "{{choose: x, true=yes, false=no}} text",
            lambda: "> quote",
            lambda: "> [!DRAFTING]\n> note",
        ])()

    blocks = [block() for _ in range(rng.randrange(4))]
    for number in range(rng.randrange(3)):
        blocks += [f"## H {{#{prefix}h{number}{rng.choice(['', ' when=x', ' when=!z'])}}}", block()]
    return "\n\n".join(blocks) + "\n" if blocks else "Text.\n"


@pytest.mark.parametrize("seed", range(150))
def test_a_template_without_errors_is_assembled_into_a_document_without_any(seed: int) -> None:
    rng = random.Random(seed)
    files = {"a.lgd": _random_file(rng, "a"), "b.lgd": _random_file(rng, "b")}
    body = rng.choice(["# One\n", "Text.\n", "# One {when=x}\n", "Text.\n\n# One\n\nText.\n"])
    source = _source(body, "a.lgd", "b.lgd", when=rng.choice(["", "", "z"]))
    outputs = _assembled(source, files, {"x": rng.random() < 0.5, "z": rng.random() < 0.5, "c": rng.choice(["one", "two"])})
    assert not any("when=" in text for text in outputs.values())


def test_every_file_of_the_combined_document_knows_whether_it_is_headed() -> None:
    seen = []
    weave = combined.weave

    def spy(*args, **kwargs):
        seen.append(weave(*args, **kwargs))
        return seen[-1]

    source = _source("{{include: p.lgd}}\n\n# One\n\n{{include: s.lgd}}\n", "a.lgd", questions="")
    files = {"p.lgd": "p\n\n{{include: q.lgd}}\n", "q.lgd": "q\n", "s.lgd": "s\n\n{{include: t.lgd}}\n", "t.lgd": "t\n",
             "a.lgd": "a\n\n{{include: u.lgd}}\n", "u.lgd": "u\n"}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("legaldown.validator.fragments.weave", spy)
        validate(parse(source), resolve=files.get)
    assert {place.path: place.headed for place in seen[0].instances} == {
        "": False, "p.lgd": False, "q.lgd": False, "s.lgd": True, "t.lgd": True, "a.lgd": True, "u.lgd": True}

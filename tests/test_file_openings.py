"""What stands in a file before its first heading, its opening: text of the section the file is used in (§5.7), so that
a condition there is decided by assembly (§T7.2) as ``validate`` judges it. An attachment file always stands under a
heading, that made of its ``title`` (§12.4); a fragment does where its include is in a section."""
from __future__ import annotations

import random

import pytest

from legaldown import parse, parse_template, validate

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
    """The files of the assembled template, which has no Error and is assembled into documents that have none (§T7.4)."""
    assert _errors(source, files) == []
    result = parse_template(source, resolve=files.get).form(answers).assemble()
    assert result.ok, result.diagnostics
    assert _errors(result.output, dict(result.files), final=True) == []
    return {"": result.output, **result.files}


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


def test_a_fragment_validated_alone_for_a_template_is_held_to_the_same() -> None:
    document = parse("- P {when=x}\n- B\n\nC {#c when=x}\n\nD {when=x}\n")
    found = [(d.rule, d.level, d.line) for d in validate(document, fragment=True, template=True).diagnostics
             if not d.host_dependent]
    assert found == [("template-fragment-invalid", "error", line) for line in (1, 4, 6)]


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

"""Hostile documents: no crash, and time that grows with the length of the text and not with its square."""
from __future__ import annotations

import time

import pytest

from legaldown import FrontmatterError, parse, parse_template, serialize, validate

FRONT = "---\ntitle: T\nquestions:\n  q:\n    type: boolean\n---\n\n# A {#a}\n\n"


def _questions(n: int) -> str:
    return "---\ntitle: T\nquestions:\n" + "".join(f"  q{i}:\n    type: boolean\n" for i in range(n)) + "---\n\n"


def _choices(n: int, two: str, many: str = "s") -> str:
    values = "".join(f"      v{i}: V\n" for i in range(n))
    kinds = {"c": values, many: values, two: "      l: L\n      r: R\n"}
    return "---\ntitle: T\nquestions:\n" + "".join(
        f"  {name}:\n    type: choice\n    choices:\n{choices}" for name, choices in kinds.items()
    ) + "---\n\n"


_SHAPES = {
    "sections of one title": lambda n: FRONT + "# T\n\nx\n\n" * n,
    "conditional sections of one title": lambda n: FRONT + "# T {when=q}\n\n# T {when=!q}\n\n" * n,
    "many questions": lambda n: _questions(n) + "".join(f"# T {{#t when=q{i}}}\n\nx\n\n" for i in range(n)),
    "references to alternatives": lambda n: _questions(n) + "".join(f"# T {{#t{i} when=q{i}}}\n\n{{{{ref: t{i}}}}}\n\n" for i in range(n)),
    "definitions on a line": lambda n: FRONT + '"T" {{def: t}} ' * n,
    "emphasized definitions": lambda n: FRONT + '**"T" {{def: t}}** *b* ' * n,
    "placeholders on a line": lambda n: FRONT + "{{placeholder: p}} " * n,
    "unclosed directives": lambda n: FRONT + "{{ref: a" * n,
    "unclosed code": lambda n: FRONT + "`` x ` " * n,
    "unclosed comments": lambda n: FRONT + "x <!-- " * n,
    "brackets": lambda n: FRONT + "[" * n,
    "nested links": lambda n: FRONT + "[" * n + "a" + "](u)" * n,
    "stars": lambda n: FRONT + "**a *b " * n,
    "quotes": lambda n: FRONT + "> a\n\n" * n,
    "a deep quote": lambda n: FRONT + ">" * n + " a",
    "a deep list": lambda n: FRONT + "- " * n + "a",
    "a long list": lambda n: FRONT + "- a {when=q}\n" * n,
    "a long table": lambda n: FRONT + "| a |\n|---|\n" + "| b |\n" * n,
    "lines of a paragraph": lambda n: FRONT + "a\n" * n,
    "references to nothing": lambda n: FRONT + "".join(f"# T{i} {{#t{i}}}\n\n{{{{ref: x{i}}}}}\n\n" for i in range(n)),
    "comments left open in HTML": lambda n: FRONT + "<div>" + "<!--a" * n,
    "comments left open on lines": lambda n: FRONT + "<!--\n" * n,
    "markers left open": lambda n: FRONT + "x " + "{#" * n,
    "links and emphasis": lambda n: FRONT + "[*a*](https://x) " * n,
    "stars that nothing closes": lambda n: FRONT + "# " + "*a " * n + "b_ " * n,
    "a section for each choice in another's": lambda n: _choices(n // 2, "a") + "# O {when=a:l}\n\n" + "".join(
        f"## T {{#t when=c:v{i}}}\n\nx\n\n" for i in range(n // 2)
    ),
    "a section for each choice but one": lambda n: _choices(n // 2, "z") + "# O {when=z:l}\n\n" + "".join(
        f"## T {{#t when=c:v{i}}}\n\nx\n\n" for i in range(n // 4)
    ) + "# P {when=!z:l}\n\n" + "".join(f"## T {{#t when=!c:v{i}}}\n\nx\n\n" for i in range(n // 4)),
    "references with a condition each to a section for each choice": lambda n: _choices(n // 2, "a", many="r") + "".join(
        f"# T {{#t when=c:v{i}}}\n\nx\n\n# R {{when=!r:v{i}}}\n\n{{{{ref: t}}}}\n\n" for i in range(n // 4)
    ),
    "a drafting note with lines outside it": lambda n: FRONT + "> [!DRAFTING]\n" + "".join(f"> a{i}\nb{i}\n" for i in range(n)),
    "separate lists": lambda n: FRONT + "- a\n- b\n\nt\n\n" * (n // 4),
    "a title of blanks left open": lambda n: '---\ntitle: "' + "{{placeholder: x " * n + '"\n---\n\n# A\n',
    "attachments": lambda n: "---\ntitle: T\nattachments:\n" + "".join(
        f"  - id: a{i}\n    title: S\n    file: a{i}.pdf\n" for i in range(n // 4)
    ) + "---\n\n# A\n\n" + "".join(f"{{{{attach: a{i}}}}}\n\n" for i in range(n // 4)),
    "a section for each choice": lambda n: "---\ntitle: T\nquestions:\n  c:\n    type: choice\n    choices:\n" + "".join(
        f"      v{i}: V\n" for i in range(n // 2)
    ) + "---\n\n" + "".join(f"# T {{#t when=c:v{i}}}\n\nx\n\n" for i in range(n // 2)),
}


def _seconds(call) -> float:
    start = time.perf_counter()
    call()
    return time.perf_counter() - start


@pytest.mark.parametrize("shape", _SHAPES)
def test_time_grows_with_the_length(shape):
    """Four times the text takes no more than about four times as long (16 would be its square)."""
    def run(n: int) -> None:
        text = _SHAPES[shape](n)
        document = parse(text)
        validate(document)
        serialize(document)
        parse_template(text).form({"q": "true"}).assemble()

    for _attempt in range(3):
        small, large = min(_seconds(lambda: run(500)) for _ in range(2)), _seconds(lambda: run(2000))
        if large < 0.25 or large < 9 * small:
            return
    pytest.fail(f"500: {small:.2f} s, 2000: {large:.2f} s")


def test_frontmatter_nested_too_deep_is_unreadable():
    for value in ("[" * 5000 + "]" * 5000, "{a: " * 5000 + "}" * 5000):
        with pytest.raises(FrontmatterError, match="100 deep"):
            parse(f"---\ntitle: T\nx: {value}\n---\n")
    parse("---\ntitle: T\nx: " + "[" * 50 + "]" * 50 + "\n---\n")


@pytest.mark.parametrize("depth", [16, 17, 40])
def test_what_a_deep_quote_holds_is_checked(depth):
    found = validate(parse(f"{FRONT}{'> ' * depth}{{{{ref: nowhere}}}}\n"))
    assert ("ref-broken", 10) in {(each.rule, each.line) for each in found.diagnostics}

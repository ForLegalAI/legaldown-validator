"""Underlined text (§4.1), and the messages about markers, where the corpus has no case."""
from __future__ import annotations

import pytest

from legaldown import parse, validate


def _lines(body: str, rule: str) -> list[int | None]:
    found = validate(parse(f"---\ntitle: T\n---\n\n# A {{#a}}\n\n{body}\n")).diagnostics
    return [each.line for each in found if each.rule == rule]


@pytest.mark.parametrize(("body", "lines"), [
    ("Foo\n---", [8]), ("Foo\n===", [8]), ("Foo\n-", [8]), ("- a\n  ---\n- b", [8]), ("> a\n> ===", [8]),
    ("> - a\n>   --", [8]), ("- a\n  - b\n    -", [9]),
    # CommonMark: a rule with a space in it underlines nothing.
    ("Foo\n--- -", []), ("Foo\n- - -", []), ("- a\n  -    --\n- b", []), ("- a\n  - --\n- b", []), ("> a\n> -- -", []),
    ("Foo\n\n---", []), ("- a\n\n  ---\n- b", []), ("Foo\n***", []),
])
def test_an_underline_is_a_line_of_only_one_character(body, lines):
    assert _lines(body, "heading-underlined") == lines


def test_a_message_is_one_line_whatever_it_quotes():
    found = validate(parse("---\ntitle: T\n---\n\n# A {#a}\n\nText. {#Fixed\nfee}\n")).diagnostics
    assert [each.rule for each in found] == ["anchor-format"]
    assert "\n" not in found[0].message


def test_a_comment_in_a_heading_leaves_nothing_in_its_place():
    """§5.3 step 1, §8.6: neither in its identifier, its title, nor the number it begins with."""
    source = "---\ntitle: T\n---\n\n# F<!-- c -->ees\n\nSee {{ref: fees}}.\n\n# 1<!-- c -->. Term <!-- c -->\n\nx\n"
    result = validate(parse(source))
    assert [(each.title, each.identifier) for each in result.index.sections] == [("Fees", "fees"), ("1. Term", "section-1-term")]
    assert [(each.rule, each.line) for each in result.diagnostics] == [("heading-hardcoded-number", 9)]

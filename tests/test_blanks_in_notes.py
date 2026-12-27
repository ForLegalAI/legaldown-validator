"""A placeholder inside a drafting note (#112). A note is removed before anything is
filled (§T7.2 step 2), so an occurrence in one is no part of the blank: it takes no part in the
blank's type, currency or unit, and a question only notes use needs no answer (§T7.2 step 1). It
is still recognized and validated by itself (§T6), and under the final option it is still a
placeholder that remains (§16.12)."""
from __future__ import annotations

import pytest

from legaldown import parse, validate

_NOTE = "> [!DRAFTING]\n> {}\n\n"
_RULES = {
    "placeholder-type-inconsistent", "question-unused", "question-invalid", "placeholder-id-malformed",
    "placeholder-type-invalid", "placeholder-unknown-currency", "duration-invalid-unit", "choose-invalid",
    "placeholder-question-mismatch", "placeholder-unfilled", "template-construct-present", "condition-invalid",
    "directive-malformed",
}


def _document(body: str, front: str = "") -> str:
    return f"---\ntitle: Fixture\n{front}---\n\n# Scope {{#scope}}\n\n{body}"


def _result(body: str, front: str = "", **kwargs):
    return validate(parse(_document(body, front), filename="f.lgd"), **kwargs)


def _found(result) -> list[tuple[str, int | None]]:
    return [(d.rule, d.line) for d in result.diagnostics if d.rule in _RULES]


def _note(text: str) -> str:
    return _NOTE.format(text)


# ── The type, currency and unit of a blank are the body's ───────────────

def test_a_conflict_between_two_body_occurrences_is_still_an_error():
    body = "{{placeholder: fee, type=money, currency=EUR}} {{placeholder: fee, type=money, currency=USD}}\n"
    assert {rule for rule, _ in _found(_result(_note("{{placeholder: fee}}") + body))} == {"placeholder-type-inconsistent"}
    assert {rule for rule, _ in _found(_result("{{placeholder: fee}} {{placeholder: fee, type=date}}\n"))} == {
        "placeholder-type-inconsistent"
    }


def test_a_blank_only_in_a_note_is_none_and_draws_nothing():
    result = _result(_note("Fee {{placeholder: fee, type=money, currency=USD}}."))
    assert _found(result) == [] and "fee" not in result.index.blanks


def test_a_blank_in_a_note_and_the_body_takes_its_facts_from_the_body():
    result = _result(
        _note("{{placeholder: fee, type=money, currency=USD}}") + "Pay {{placeholder: fee, type=money}}.\n",
    )
    blank = result.index.blanks["fee"]
    assert (blank.type, blank.fixed, blank.consistent) == ("money", "", True)


# ── A question only a note uses is unused ───────────────────────────────

def test_a_decision_question_only_a_note_choose_uses_is_unused():
    front = "questions:\n  vat:\n    type: boolean\n"
    choose = "{{choose: vat, true=\"with VAT\", false=\"without\"}}"
    assert _found(_result(_note(choose), front)) == [("question-unused", 4)]
    assert _found(_result(_note(choose) + choose + "\n", front)) == []


def test_a_question_a_condition_uses_is_used_whatever_the_notes_do():
    front = "questions:\n  vat:\n    type: boolean\n"
    choose = _note("{{choose: vat, true=\"with VAT\", false=\"without\"}}")
    assert _found(_result("Text. {when=vat}\n\n" + choose, front)) == []


# ── What a note's occurrence still draws, by itself (§T6) ─────────────

@pytest.mark.parametrize(("directive", "rule"), [
    ("{{placeholder: Fee}}", "placeholder-id-malformed"),
    ("{{placeholder: fee, type=number}}", "placeholder-type-invalid"),
    ("{{placeholder: fee, type=money, currency=ZZZ}}", "placeholder-unknown-currency"),
    ("{{placeholder: fee, type=duration, unit=M}}", "duration-invalid-unit"),
])
def test_a_note_placeholder_is_validated_by_itself(directive, rule):
    assert rule in {r for r, _ in _found(_result(_note(directive)))}


def test_a_note_placeholder_is_held_to_its_declared_question():
    front = "questions:\n  fee:\n    type: money\n  vat:\n    type: boolean\n"
    rules = _found(_result(_note("{{placeholder: fee, type=text}} {{placeholder: vat}}"), front))
    assert [r for r, _ in rules].count("placeholder-question-mismatch") == 2


# ── The final option (§16.12) ────────────────────────────────────────────

def test_a_placeholder_in_a_note_is_still_unfilled_under_the_final_option():
    note = _note("{{placeholder: fee}}")
    result = _result(note, final=True)
    assert {r for r, _ in _found(result)} == {"placeholder-unfilled", "template-construct-present"}
    assert [r for r, _ in _found(_result("Pay {{placeholder: fee}}.\n", final=True))] == ["placeholder-unfilled"]


# ── The forms of a note ─────────────────────────────────────────────────

# ── Assembly reads a blank as the validator does ────────────────────────

"""The reasoning over conditions (§T4), against trying every set of answers."""
from __future__ import annotations

import itertools
import random

import pytest

from legaldown.grammar import Condition, Questions
from legaldown.validator.conditions import Alternatives

_QUESTIONS = Questions({
    "a": {"type": "boolean"}, "b": {"type": "boolean"},
    "c": {"type": "choice", "choices": {"x": "X", "y": "Y", "z": "Z"}},
    "d": {"type": "choice", "choices": {"x": "X", "y": "Y"}},
})
_NAMES = ("a", "b", "c", "d")
_ANSWERS = [dict(zip(_NAMES, each, strict=True)) for each in itertools.product(*(_QUESTIONS.answers(q) for q in _NAMES))]


def _condition(rng: random.Random) -> Condition:
    question = rng.choice(_NAMES)
    value = rng.choice(_QUESTIONS.answers(question)) if question in "cd" else None
    return Condition(question, value, rng.random() < 0.4)


def _presence(rng: random.Random, most: int) -> frozenset[Condition]:
    return frozenset(_condition(rng) for _ in range(rng.randint(0, most)))


def _when(presence: frozenset[Condition]) -> list[int]:
    """The sets of answers, by number, with which a unit of this presence appears."""
    return [n for n, answers in enumerate(_ANSWERS) if all(each.holds(answers[each.question]) for each in presence)]


@pytest.mark.parametrize("seed", range(8))
def test_together_covers_and_satisfiable_are_what_trying_every_answer_gives(seed):
    rng = random.Random(seed)
    for _ in range(400):
        one, other = _presence(rng, 3), _presence(rng, 3)
        first, second = set(_when(one)), set(_when(other))
        assert _QUESTIONS.satisfiable(one) == bool(first), one
        assert _QUESTIONS.together(one, other) == bool(first & second), (one, other)
        if second:
            assert _QUESTIONS.covers(one, other) == (second <= first), (one, other)


@pytest.mark.parametrize("seed", range(8))
def test_safe_is_the_rule_of_the_specification_and_never_wrong(seed):
    """§T4: safe with one declaration that is always there with the reference, or with one question for each of
    whose answers there is such a declaration."""
    rng = random.Random(seed)
    outcomes = set()
    for _ in range(400):
        reference, declarations = _presence(rng, 2), [_presence(rng, 2) for _ in range(rng.randint(0, 4))]
        here, sets = set(_when(reference)), [set(_when(each)) for each in declarations]
        expected = not here or any(here <= each for each in sets) or any(
            all(
                any(part <= each for each in sets)
                for answer in _QUESTIONS.answers(question)
                if (part := {n for n in here if _ANSWERS[n][question] == answer})
            )
            for question in _NAMES
        )
        safe = _QUESTIONS.safe(declarations, reference)
        assert safe == expected, (declarations, reference)
        assert not safe or here <= set().union(*sets)
        outcomes.add(safe)
    assert outcomes == {True, False}


@pytest.mark.parametrize("seed", range(8))
def test_alternatives_are_found_as_by_comparing_each_with_every_other(seed):
    rng = random.Random(seed)
    for _ in range(300):
        added = [_presence(rng, 2) for _ in range(rng.randint(0, 7))]
        places, distinct = Alternatives(_QUESTIONS, added), list(dict.fromkeys(added))
        assert list(places) == distinct and len(places) == len(distinct)
        for presence in (*distinct, _presence(rng, 3)):
            both = [each for each in distinct if _QUESTIONS.together(each, presence)]
            assert places.together(presence) == next(iter(both), None)
            assert places.together(presence, but=presence) == next((each for each in both if each != presence), None)
            assert set(both) <= set(places.beside(presence))
            assert _QUESTIONS.safe(places, presence) == _QUESTIONS.safe(distinct, presence)

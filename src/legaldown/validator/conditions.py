"""Decision questions, conditions on them (§T3), and the reasoning over them (§T4).

A condition is one test of one decision question. A unit's *presence* is the
set of conditions that must all hold for it to appear in an assembled document:
its own, and those of every unit enclosing it. Answers are texts, as
everything in the frontmatter is: a boolean question's are ``true`` and ``false``.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

_CONDITION_RE = re.compile(r"(!?)([a-z][a-z0-9-]*)(?::([a-z][a-z0-9-]*))?")
VALUE_TYPES = ("text", "date", "money", "duration")
DECISION_TYPES = ("boolean", "choice")


@dataclass(frozen=True, slots=True)
class Condition:
    """``q``, ``!q``, ``q:v``, or ``!q:v`` (§T3)."""

    question: str
    value: str | None = None  # the choice value, or None for a boolean test
    negated: bool = False

    def holds(self, answer: str) -> bool:
        """True if the condition holds when its question's answer is *answer*."""
        return (answer == ("true" if self.value is None else self.value)) != self.negated

    def __str__(self) -> str:
        value = f":{self.value}" if self.value is not None else ""
        return f"{'!' if self.negated else ''}{self.question}{value}"


#: A unit's presence: the conditions that must all hold for it to appear.
Presence = frozenset[Condition]
ALWAYS: Presence = frozenset()


def parse_condition(text: str) -> Condition | None:
    """The condition *text* writes, or None when it does not follow
    ``[ "!" ] identifier [ ":" identifier ]``."""
    match = _CONDITION_RE.fullmatch(text)
    if match is None:
        return None
    negated, question, value = match.groups()
    return Condition(question, value, bool(negated))


class Questions:
    """The questions a document declares (§T2), from ``Metadata.questions``."""

    def __init__(self, declared: Any = None) -> None:
        self.entries: Mapping[str, Any] = declared if isinstance(declared, Mapping) else {}
        self._allowed: dict[Presence, dict[str, frozenset[str]]] = {}

    def type(self, question: str) -> str | None:
        """The declared type of *question*, None without a usable one."""
        entry = self.entries.get(question)
        found = entry.get("type") if isinstance(entry, Mapping) else None
        return found if found in VALUE_TYPES or found in DECISION_TYPES else None

    def answers(self, question: str) -> tuple[str, ...]:
        """The possible answers to a decision question, ``()`` for any other name."""
        kind = self.type(question)
        if kind == "boolean":
            return ("true", "false")
        choices = self.entries[question].get("choices") if kind == "choice" else None
        return tuple(choices) if isinstance(choices, Mapping) else ()

    def broken(self, question: str) -> bool:
        """True for a question that is declared, but not in a way it can be used
        (question-invalid says so)."""
        kind = self.type(question)
        return question in self.entries and (kind is None or kind == "choice" and not self.answers(question))

    # ── Conditions ────────────────────────────────────────────────

    def condition_problem(self, condition: Condition | None) -> str:
        """Why *condition* is not valid here (condition-invalid, §T3), or ``""``."""
        if condition is None:
            return "must have the form 'question', '!question', 'question:value' or '!question:value'"
        question = condition.question
        kind = self.type(question)
        if self.broken(question):
            return ""
        if kind not in DECISION_TYPES:
            declared = f"is a {kind} question" if kind else "is not declared"
            return f"names '{question}', which {declared}: a condition tests a boolean or choice question"
        if kind == "boolean" and condition.value is not None:
            return f"tests a value of '{question}', a boolean question: write '{question}' or '!{question}'"
        if kind == "choice" and condition.value is None:
            return f"names '{question}', a choice question, without a value: write '{question}:value'"
        if kind == "choice" and condition.value not in self.answers(question):
            return f"tests the value '{condition.value}', which '{question}' does not declare"
        return ""

    def allowed(self, presence: Presence) -> dict[str, frozenset[str]]:
        """For each question that *presence* tests, the answers that its conditions allow."""
        found = self._allowed.get(presence)
        if found is None:
            found = {}
            for condition in presence:
                answers = found.get(condition.question)
                if answers is None:
                    answers = frozenset(self.answers(condition.question))
                found[condition.question] = frozenset(filter(condition.holds, answers))
            self._allowed[presence] = found
        return found

    def satisfiable(self, presence: Presence) -> bool:
        """True if some answers make every condition of *presence* true (§T4)."""
        return all(self.allowed(presence).values())

    def together(self, one: Presence, other: Presence) -> bool:
        """True if the units of these presences can both appear (they are not mutually exclusive)."""
        if not one or not other or one == other:
            return self.satisfiable(one or other)
        first, second = self.allowed(one), self.allowed(other)
        return all(first.values()) and all(second.values()) and all(
            not first[question].isdisjoint(second[question]) for question in first.keys() & second.keys()
        )

    def covers(self, declaration: Presence, reference: Presence, *, but: str | None = None) -> bool:
        """True if *declaration* is present whenever *reference* is (§T4), whatever the answer to the
        question *but* does to it."""
        given = self.allowed(reference)
        return all(
            (given[question] if question in given else frozenset(self.answers(question))) <= allowed
            for question, allowed in self.allowed(declaration).items() if question != but
        )

    def safe(self, declarations: Iterable[Presence], reference: Presence) -> bool:
        """True if a reference of this presence always finds one of *declarations* (§T4): one that is there
        whenever it is, or for each answer to one question one that is there with that answer."""
        declarations = list(dict.fromkeys(declarations))
        if any(self.covers(each, reference) for each in declarations) or not self.satisfiable(reference):
            return True
        testing: dict[str, list[Presence]] = {}
        for each in declarations:
            for question in self.allowed(each):
                testing.setdefault(question, []).append(each)
        given = self.allowed(reference)
        for question, those in testing.items():
            missing = set(given[question] if question in given else self.answers(question))
            for each in those:
                if not missing.isdisjoint(self.allowed(each)[question]) and self.covers(each, reference, but=question):
                    missing -= self.allowed(each)[question]
            if not missing:
                return True
        return False

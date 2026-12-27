"""Decision questions, conditions on them (§T3), and the reasoning over them (§T4).

A condition is one test of one decision question. A unit's *presence* is the
set of conditions that must all hold for it to appear in an assembled document:
its own, and those of every unit enclosing it. Answers are texts, as
everything in the frontmatter is: a boolean question's are ``true`` and ``false``.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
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
    """The questions a document declares (§T2), from ``Metadata.questions``. *known*: False when the
    frontmatter does not say which there are (§3.1). Of a question that is not known, or is declared in
    a way it cannot be used, it says only what holds for any declaration of two answers or more."""

    def __init__(self, declared: Any = None, *, known: bool = True) -> None:
        self.known = known
        self.entries: Mapping[str, Any] = declared if isinstance(declared, Mapping) else {}
        self._allowed: dict[Presence, dict[str, Answers]] = {}
        self._answers: dict[str, frozenset[str]] = {}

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
        return question in self.entries and (kind is None or kind == "choice" and not self._known(question))

    def open(self, question: str) -> bool:
        """True for a question whose answers are not known."""
        return not self.known or self.broken(question)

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
        if kind == "choice" and condition.value not in self._known(question):
            return f"tests the value '{condition.value}', which '{question}' does not declare"
        return ""

    def allowed(self, presence: Presence) -> dict[str, Answers]:
        """For each question that *presence* tests, the answers that its conditions allow."""
        found = self._allowed.get(presence)
        if found is None:
            found = {}
            for condition in presence:
                question = condition.question
                if question not in found:
                    found[question] = Answers(frozenset(), all_but=True)
                found[question] = found[question].minus(self._refused(condition))
            for question, answers in found.items():
                known = self._known(question)
                if answers.all_but and len(known) <= 8 and not self.open(question):
                    found[question] = Answers(known - answers.named)  # (few enough to name: see ``Alternatives``)
            self._allowed[presence] = found
        return found

    def _refused(self, condition: Condition) -> Answers:
        """The answers with which *condition* does not hold."""
        only = frozenset({condition.value if condition.value is not None else "true"})
        if not self.open(condition.question):
            only &= self._known(condition.question)
        return Answers(only, all_but=not condition.negated)

    def _known(self, question: str) -> frozenset[str]:
        found = self._answers.get(question)
        if found is None:
            found = self._answers[question] = frozenset(self.answers(question))
        return found

    def _none(self, question: str, answers: Answers) -> bool:
        """True if *answers* are no answers to *question*, or may be none when its answers are not known."""
        if not answers.all_but:
            return not answers.named
        return len(answers.named) >= (2 if self.open(question) else len(self._known(question)))

    def satisfiable(self, presence: Presence) -> bool:
        """True if some answers make every condition of *presence* true (§T4)."""
        return not any(self._none(question, answers) for question, answers in self.allowed(presence).items())

    def together(self, one: Presence, other: Presence) -> bool:
        """True if the units of these presences can both appear (they are not mutually exclusive)."""
        if not self.satisfiable(one) or not self.satisfiable(other):
            return False
        first, second = self.allowed(one), self.allowed(other)
        return one == other or not any(
            self._none(question, first[question].both(second[question])) for question in first.keys() & second.keys()
        )

    def covers(self, declaration: Presence, reference: Presence, *, but: str | None = None) -> bool:
        """True if *declaration* is present whenever *reference* is (§T4), whatever the answer to the
        question *but* does to it."""
        given = self.allowed(reference)
        return all(
            self._none(question, given.get(question, _EVERY).minus(allowed))
            for question, allowed in self.allowed(declaration).items() if question != but
        )

    def safe(self, declarations: Iterable[Presence], reference: Presence) -> bool:
        """True if a reference of this presence always finds one of *declarations* (§T4): one that is there
        whenever it is, or for each answer to one question one that is there with that answer."""
        if not isinstance(declarations, Alternatives):
            declarations = Alternatives(self, declarations)
        if any(self.open(each) for each in declarations.testing) or any(self.open(each.question) for each in reference):
            return True  # (nothing shows that it is not)
        if any(self.covers(each, reference) for each in declarations.beside(reference)) or not self.satisfiable(reference):
            return True
        given = self.allowed(reference)
        for question, those in declarations.testing.items():
            # The answers left without a declaration: these, without the ones *found*.
            missing, found = given.get(question, _EVERY), set[str]()
            for each in those:
                if not self.covers(each, reference, but=question):
                    continue
                allowed = self.allowed(each)[question]
                if allowed.all_but:
                    missing = missing.minus(allowed)
                else:
                    found |= allowed.named
            left = len(found | missing.named) < len(self._known(question)) if missing.all_but else missing.named - found
            if not left:
                return True
        return False


@dataclass(frozen=True, slots=True)
class Answers:
    """Some of the answers to a question: those *named*, or with *all_but* every other one. A
    question can have thousands, and each of thousands of conditions names one."""

    named: frozenset[str]
    all_but: bool = False

    def both(self, other: Answers) -> Answers:
        """The answers that are in this and in *other*."""
        if self.all_but and other.all_but:
            return Answers(self.named | other.named, all_but=True)
        if self.all_but:
            return Answers(other.named - self.named)
        return Answers(self.named - other.named if other.all_but else self.named & other.named)

    def minus(self, other: Answers) -> Answers:
        """The answers of this that are not in *other*."""
        return self.both(Answers(other.named, not other.all_but))


_EVERY = Answers(frozenset(), all_but=True)


class Alternatives:
    """The presences of the places that have one identifier, each once, in the order they are added.

    A template can give an identifier to one place for each of thousands of answers. So that not
    every place is compared with every other, they are kept by the answers they need, for the first
    few questions of which a place needs certain answers."""

    _MOST = 8  # questions that the places are kept by: each place is kept for each of them

    def __init__(self, questions: Questions, presences: Iterable[Presence] = ()) -> None:
        self._questions = questions
        self._places: dict[Presence, int] = {}
        #: The places that test each question.
        self.testing: dict[str, list[Presence]] = {}
        #: By question, the places that need each answer to it, and those that need no certain one.
        self._by_answer: dict[str, tuple[dict[str, list[Presence]], list[Presence]]] = {}
        for each in presences:
            self.add(each)

    def __iter__(self) -> Iterator[Presence]:
        return iter(self._places)

    def __len__(self) -> int:
        return len(self._places)

    def add(self, presence: Presence) -> None:
        if presence in self._places:
            return
        needed = self._questions.allowed(presence)
        for question, answers in needed.items():
            self.testing.setdefault(question, []).append(presence)
            if not answers.all_but and question not in self._by_answer and len(self._by_answer) < self._MOST:
                self._by_answer[question] = {}, list(self._places)
        self._places[presence] = len(self._places)
        for question, (by_answer, others) in self._by_answer.items():
            answers = needed.get(question, _EVERY)
            if answers.all_but:
                others.append(presence)
            for answer in () if answers.all_but else answers.named:
                by_answer.setdefault(answer, []).append(presence)

    def _groups(self, presence: Presence) -> list[Iterable[Presence]]:
        """Groups of places, each in order, that hold all that can be there together with *presence*."""
        fewest: list[Iterable[Presence]] = [self._places]
        size = len(self._places)
        for question, answers in self._questions.allowed(presence).items():
            if question in self._by_answer and not answers.all_but:
                by_answer, others = self._by_answer[question]
                groups = [others, *(by_answer[answer] for answer in answers.named if answer in by_answer)]
                if (count := sum(map(len, groups))) < size:
                    fewest, size = [*groups], count
        return fewest

    def beside(self, presence: Presence) -> Iterator[Presence]:
        """The presences that can be there together with *presence*, and some that cannot."""
        for group in self._groups(presence):
            yield from group

    def together(self, presence: Presence, *, but: Presence | None = None) -> Presence | None:
        """The first presence other than *but* that can be there together with *presence*, or None."""
        found = [
            next((each for each in group if each != but and self._questions.together(each, presence)), None)
            for group in self._groups(presence)
        ]
        return min((each for each in found if each is not None), key=self._places.__getitem__, default=None)

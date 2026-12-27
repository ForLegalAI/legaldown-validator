"""Answers sets (§T7.1) and the questions they answer (§T2).

Every answer is a text, as every value of the frontmatter is: ``"true"``,
``"48000.00 EUR"``, ``"2026-10-01"``.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .frontmatter import FrontmatterError, read_answers
from .markdown import LINE_ENDING_RE
from .validator.metadata import answer_problem, disagreement
from .values import DURATION_UNITS, KNOWN_CURRENCIES, VALID_DURATION_UNITS, is_number

DECISIONS = ("boolean", "choice")


class AnswersError(ValueError):
    """An answers set that cannot be used (answer-invalid, §T7.1): it is not YAML or
    JSON, not a map, or uses what frontmatter must not. ``line`` is where."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.line = line


class Answers(dict[str, Any]):
    """An answers set as read from a file: question ids and their answers. ``file`` is
    the name of the file and ``lines`` the line of each id, for diagnostics."""

    def __init__(self, answers: Mapping[str, Any] | None = None, *, file: str = "", lines: Mapping[str, int] | None = None) -> None:
        super().__init__(answers or {})
        self.file = file
        self.lines = dict(lines or {})


def parse_answers(text: str, *, file: str = "") -> Answers:
    """The answers set that *text* holds, in YAML or JSON (§T7.1). The values are the
    texts as written, and None for a question without an answer. A list or map is kept, for
    ``Template.form`` to report. Raises ``AnswersError``."""
    source = LINE_ENDING_RE.sub("\n", text.removeprefix("\ufeff"))
    if source.lstrip(" \t\n").startswith("{"):
        found = _json(source, file)
        if found is not None:
            return found
    try:
        root = read_answers(source)
    except FrontmatterError as exc:
        raise AnswersError(str(exc), exc.line) from exc
    return Answers(root.plain(), file=file, lines={key: entry.key.line for key, entry in root.entries.items()})


def _json(source: str, file: str) -> Answers | None:
    """*source* as JSON, or None when it is none: YAML's flow style looks like it. YAML
    reads JSON too, but not its tabs, nor a character written as two ``\\u`` escapes."""

    def pairs(found: list[tuple[str, Any]]) -> dict[str, Any]:
        keys = [key for key, _value in found]
        for key in keys:
            if keys.count(key) > 1:
                at = [match.start() for match in re.finditer(re.escape(json.dumps(key, ensure_ascii=False)) + r"\s*:", source)]
                raise AnswersError(f"the key '{key}' is repeated", source.count("\n", 0, at[1]) + 1 if len(at) > 1 else None)
        return dict(found)

    try:
        read = json.loads(source, parse_int=str, parse_float=str, object_pairs_hook=pairs)
    except (json.JSONDecodeError, RecursionError):
        return None
    words = {True: "true", False: "false"}
    answers = {key: words[value] if isinstance(value, bool) else value for key, value in read.items()}
    lines = {}
    for key in answers:
        found = re.search(re.escape(json.dumps(key, ensure_ascii=False)) + r"\s*:", source)
        if found is not None:
            lines[key] = source.count("\n", 0, found.start()) + 1
    return Answers(answers, file=file, lines=lines)


def load_answers(path: str | os.PathLike[str]) -> Answers:
    """The answers set in the YAML or JSON file at *path* (``parse_answers``), empty for
    an empty file. Raises ``OSError`` when the file cannot be read, and
    ``AnswersError`` when it is not UTF-8 or no answers set."""
    try:
        text = Path(path).read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AnswersError(f"it is not UTF-8: {exc}") from exc
    return parse_answers(text, file=str(path))


def as_text(answer: Any) -> str | None:
    """*answer* as the text it is in an answers set, None for what is no text. A program
    may give ``True``, an ``int`` or a ``date``; a ``float`` has lost how it was written."""
    if isinstance(answer, str):
        return str(answer)
    if isinstance(answer, bool):
        return "true" if answer else "false"
    if isinstance(answer, date) and not isinstance(answer, datetime):
        return answer.isoformat()
    if isinstance(answer, int):
        try:
            return str(answer)
        except ValueError:  # too long for Python to write
            return None
    return None


@dataclass(frozen=True)
class Question:
    """One question the person filling a template is asked (§T2): declared in
    ``questions``, or implicit, an undeclared placeholder with no prompt and no default.
    ``currency`` or ``unit`` (in the singular) is set when every placeholder for the question fixes
    the same one: then the number alone is an answer. ``fixes`` names every currency
    or unit that a placeholder fixes; an answer must not disagree with one (§T7.2)."""

    id: str
    type: str
    prompt: str = ""
    default: str | None = None
    choices: Mapping[str, str] = field(default_factory=dict)
    currency: str | None = None
    unit: str | None = None
    declared: bool = True
    fixes: tuple[str, ...] = ()

    @property
    def is_decision(self) -> bool:
        return self.type in DECISIONS

    @property
    def _fixed(self) -> str:
        return self.currency or self.unit or ""

    def problem(self, answer: Any) -> str | None:
        """Why *answer* is no answer to this question (§T7.1), or None when it is one."""
        text = as_text(answer)
        if text is None:
            return "it is a list or a map, and an answer is one text" if isinstance(answer, (list, dict)) else "it is no text"
        fixes = set(self.fixes) or ({self._fixed} if self._fixed else set())
        return (
            answer_problem(text, self.type, tuple(self.choices), self._fixed or None)
            or disagreement(text, self.type, fixes)
            or None
        )

    @property
    def hint(self) -> str:
        """What to type to answer it, as a phrase to follow "Enter"."""
        if self.type == "boolean":
            return "yes or no"
        if self.type == "date":
            return "a date, YYYY-MM-DD"
        if self.type == "choice":
            return "one of: " + ", ".join(
                f"{key} ({label})" if label and label.casefold() != key.casefold() else key
                for key, label in self.choices.items()
            )
        if self.type == "money":
            return f"an amount, like 48000.00 (in {self.currency})" if self.currency else "an amount and a currency, like 48000.00 EUR"
        if self.type == "duration":
            return f"a number, like 6 (in {self.unit}s)" if self.unit else "a number and a unit, like 6 months"
        return "text"

    @property
    def accepts(self) -> dict[str, Any]:
        """What the question accepts, for a form or an agent to build its input from:
        ``kind`` (the type), and what that kind needs."""
        if self.type == "boolean":
            return {"kind": "boolean", "answers": ["true", "false"]}
        if self.type == "date":
            return {"kind": "date", "format": "YYYY-MM-DD"}
        if self.type == "choice":
            return {"kind": "choice", "choices": [{"key": key, "label": label} for key, label in self.choices.items()]}
        if self.type == "money":
            return {"kind": "money", "currency": self.currency}
        if self.type == "duration":
            return {"kind": "duration", "unit": self.unit, "units": [f"{unit}s" for unit in DURATION_UNITS]}
        return {"kind": "text"}

    def to_text(self, answer: Any) -> str:
        """*answer* as a person would type it (``from_text``): ``yes`` and ``no`` for a
        boolean question; the empty text for no answer or for what is no text."""
        text = as_text(answer) or ""
        return {"true": "yes", "false": "no"}.get(text, text) if self.type == "boolean" else text

    def from_text(self, text: str) -> str | None:
        """The answer that a person gives by typing *text*, or None for no answer (the
        empty text). Spaces around it are dropped, ``yes``, ``y``, ``no`` and ``n`` answer a boolean
        question, a choice is named by its id or its label, and a currency or unit may be
        written in any case. Raises ``ValueError``, saying what to enter, for text that is no answer."""
        if not isinstance(text, str):
            raise TypeError(f"the text of an answer is a string, not {type(text).__name__}")
        text = text.strip()
        if not text:
            return None
        word = text.casefold()
        if self.type == "boolean":
            text = {"yes": "true", "y": "true", "no": "false", "n": "false"}.get(word, word)
        elif self.type == "choice" and text not in self.choices:
            found = [key for key in self.choices if key.casefold() == word]
            found = found or [key for key, label in self.choices.items() if label.casefold() == word]
            if len(found) > 1:
                raise ValueError(f"'{text}' is the label of more than one choice ({', '.join(found)}); enter {self.hint}.")
            text = found[0] if found else text
        elif self.type in ("money", "duration"):
            number, _space, unit = text.partition(" ")
            unit = unit.strip()
            known = KNOWN_CURRENCIES if self.type == "money" else VALID_DURATION_UNITS
            changed = unit.upper() if self.type == "money" else unit.lower()
            text = f"{number} {changed}" if is_number(number) and changed in known else text
        problem = self.problem(text)
        if problem is not None:
            raise ValueError(f"Enter {self.hint}. ({problem})" if self.type not in DECISIONS else f"Enter {self.hint}.")
        return text


__all__ = ["Answers", "AnswersError", "Question", "as_text", "load_answers", "parse_answers"]

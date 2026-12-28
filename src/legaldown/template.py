"""Templates and their forms (LegalDown Templates, §T1 to §T10): a template read once,
and what is asked of the person filling it, given what they have answered so far.

``load_template`` (or ``parse_template``) reads a template with the files it
includes and its linked translations. ``Template.form(answers)`` is a snapshot of
the interview: the questions reached so far, which of them are unanswered, which stop
assembly, what is wrong with the answers given, and whether assembly can run.
It is a plain value: change the answers, ask for a new form.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from .answers import DECISIONS, Answers, AnswersError, Question, as_text, load_answers, parse_answers
from .assembly import AssemblyResult, Version, assemble, places_asking, reached
from .files import LoadFile, as_relative, file_identity, file_loader
from .parser import parse
from .validator.access import Access
from .validator.content import fixed_by
from .validator.core import analyse
from .validator.result import Diagnostic, ValidationResult
from .values import is_amount_ambiguous, split_value


def _jsonable(value: Any, depth: int = 0) -> Any:
    """*value* as strict JSON holds it: an answer that is no text is shown, not kept."""
    if value is None or isinstance(value, (str, bool)):
        return value
    text = as_text(value)
    if text is not None:
        return text
    if depth < 5 and isinstance(value, dict):
        return {str(key): _jsonable(item, depth + 1) for key, item in list(value.items())[:100]}
    if depth < 5 and isinstance(value, (list, tuple)):
        return [_jsonable(item, depth + 1) for item in value[:100]]
    return f"<{type(value).__name__}>"


def diagnostic_dict(diagnostic: Diagnostic) -> dict[str, Any]:
    """A template's problem or diagnostic as JSON-ready data, as ``Form.as_dict``
    and ``legaldown questions`` give it."""
    return {
        "rule": diagnostic.rule, "level": diagnostic.level, "message": diagnostic.message,
        "line": diagnostic.line, "file": diagnostic.file,
    }


class Template:
    """A template or draft with the files it is made of: included files, LegalDown
    attachment files, and its linked translations, which are assembled with it (§T7.2).
    Read once; ``form`` asks and assembles as often as needed. Files that change on disk
    afterwards are not seen: load it again.

    ``Template(text)`` is ``parse_template``. *resolve*, *document_root* and *path* are as
    for ``validate``: *resolve* reads the files, by default from the folder of *path*. A
    file outside that folder (``../shared/part.lgd``) is read only within a *document_root*;
    a template with a file that is not read is refused.

    Raises ``FrontmatterError`` when the template's frontmatter cannot be read.
    """

    def __init__(
        self,
        text: str,
        *,
        resolve: LoadFile | None = None,
        document_root: str | os.PathLike[str] | None = None,
        path: str | os.PathLike[str] | None = None,
    ) -> None:
        self.path: Path | None = None if path is None else Path(path).absolute()
        filename = self.path.name if self.path is not None else ""
        self._name = as_relative(filename)  # (as its files name it)
        document = parse(text, filename=filename)
        access = Access.of(self.path, resolve, None if document_root is None else Path(document_root).absolute())
        self._versions = [Version(text, analyse(document, access=access))]
        self._unread: list[Diagnostic] = []
        self._read_translations(access)
        self._places = places_asking(self._versions[0].analysis)

    def _read_translations(self, access: Access) -> None:
        """Read the linked templates, each with its files, and those they link."""
        names = {access.identity(self._name)} if self._name else set()
        own_language = self._text(self._versions[0], "language")
        for version in self._versions:  # (which grows)
            root = version.analysis.metadata.root
            translations = root.get("translations") if root is not None else None
            for code, entry in translations.entries.items() if translations is not None and translations.kind == "map" else ():
                if entry.value.kind != "text" or entry.value.empty:
                    continue
                path = access.join(version.path, entry.value.text)
                if not self._name and version.path and code == own_language:
                    self._name = path  # what the translation calls this template
                    names.add(access.identity(path))
                identity = access.identity(path)
                if identity in names:
                    continue
                names.add(identity)
                text = access.read(path) if access.look(path) == "there" else None
                if text is None:
                    self._unread.append(self._refused(version, entry.key.line, path))
                    continue
                document = parse(text, filename=path, on_frontmatter_error="keep")
                self._versions.append(Version(text, analyse(document, access=access, path_from=path), path))
        for version in self._versions:
            self._unread += [
                self._refused(version, each.line, each.name, each.file)
                for each in version.analysis.check.unread if each.kind == "fragment"
            ]

    def _names(self, path: Path) -> str | None:
        """The path, from the template's folder, by which the template or a file of it names the file at *path*,
        an image or an earlier document too; None when none does. What it names must not be overwritten."""
        if self.path is None:
            return None
        mine = file_identity(path)
        named = {self._name, *self._versions[0].analysis.check.access.named}
        return next((each for each in sorted(named) if file_identity(self.path.parent / each) == mine), None)

    @staticmethod
    def _refused(version: Version, line: int, path: str, file: str = "") -> Diagnostic:
        return Diagnostic(
            "check-not-performed", "error", f"the template is not assembled, because its file '{path}' is not read",
            line=line, file=file or version.analysis.check.main.name,
        )

    @staticmethod
    def _text(version: Version, key: str) -> str:
        root = version.analysis.metadata.root
        value = root.get(key) if root is not None else None
        return value.text if value is not None and value.kind == "text" else ""

    @cached_property
    def questions(self) -> tuple[Question, ...]:
        """Every question (§T2): the declared ones in the order of their declaration, then
        each undeclared placeholder, in the order first written."""
        analysis = self._versions[0].analysis
        questions, blanks = analysis.check.questions, analysis.combined.blanks
        found = []
        for name in [*questions.entries, *(name for name in blanks if name not in questions.entries)]:
            entry = questions.entries.get(name)
            entry = entry if isinstance(entry, Mapping) else {}
            places = [blank.directive for blank in blanks.get(name, [])]
            kind = questions.type(name) or (places[0].params.get("type", "text") if places else "text")
            fixed = [fixed_by(directive, kind) for directive in places]
            fixes = tuple(dict.fromkeys(each for each in fixed if each))
            every = fixes[0] if len(fixes) == 1 and all(fixed) else None
            default, choices = entry.get("default"), entry.get("choices")
            found.append(Question(
                id=name,
                type=kind,
                prompt=entry["prompt"] if isinstance(entry.get("prompt"), str) else "",
                default=default if isinstance(default, str) else None,
                choices={
                    key: label if isinstance(label, str) else "" for key, label in choices.items()
                } if kind == "choice" and isinstance(choices, Mapping) else {},
                currency=every if kind == "money" else None,
                unit=every if kind == "duration" else None,
                declared=name in questions.entries,
                fixes=fixes,
            ))
        return tuple(found)

    @cached_property
    def validation(self) -> ValidationResult:
        """What ``validate`` says of the template and the files it is made of."""
        return self._versions[0].analysis.result()

    @cached_property
    def problems(self) -> tuple[Diagnostic, ...]:
        """Why the template cannot be assembled, whatever the answers (§T7.2): its Errors,
        those of its linked translations, and the files that are not read. Empty when it can."""
        found = [each for each in self.validation.diagnostics if each.level == "error"]
        for version in self._versions[1:]:
            found += [
                each for each in version.analysis.check.sorted_diagnostics()
                if each.level == "error" and not each.rule.startswith("translation-")
            ]
        return tuple(dict.fromkeys(found + self._unread))

    def form(self, answers: Mapping[str, Any] | None = None) -> Form:
        """The form for *answers*, the answers so far (copied: the form does not
        change when they do). An answer is a text (§T7.1); ``True``, an ``int`` and a
        ``date`` count as the text they are written as."""
        return _build_form(self, {} if answers is None else answers)


@dataclass(slots=True, frozen=True)
class Form:
    """What is asked of the person filling a template, given the answers so
    far (``Template.form``); a snapshot.

    ``questions`` are those reached now, in the order they are reached,
    answered or not: a decision question when a condition or ``{{choose:}}``
    using it lies in a present unit, a value question when one of its
    placeholders does. A unit under a condition whose question is unanswered
    is not reached yet, so the form grows as decisions are made.

    ``unanswered`` are the reached questions with no valid answer and no
    default; ``blocking`` the decision questions among them, which stop
    assembly (§T7.2 step 1), while an unanswered value question leaves its
    blank. An answer that is not valid counts as no answer, and the default does not
    replace it. ``unused`` are the questions with an answer that are not reached:
    advisory, since one answer that changes can make many unused.

    ``diagnostics`` say what is wrong with the answers; ``ready`` is whether
    assembly can run (the template has no ``problems``, no answer is in
    error) and ``complete`` whether nothing is left blank: ready, and no
    question unanswered.
    """

    questions: tuple[Question, ...]
    unanswered: tuple[Question, ...]
    blocking: tuple[Question, ...]
    unused: tuple[str, ...]
    diagnostics: tuple[Diagnostic, ...]
    ready: bool
    complete: bool
    _template: Template = field(repr=False, compare=False)
    _answers: dict[str, Any] = field(repr=False, compare=False)
    _resolved: dict[str, str] = field(repr=False, compare=False)
    _pairs: tuple[tuple[str, Diagnostic], ...] = field(repr=False, compare=False)

    def problem(self, qid: str) -> str | None:
        """Why the answer to question *qid* — the answer given, else its
        default — is not valid, or None."""
        question = next((each for each in self._template.questions if each.id == qid), None)
        given = self._answers.get(qid)
        if question is None:
            return None
        given = question.default if given is None else given
        return None if given is None else question.problem(given)

    def as_dict(self) -> dict[str, Any]:
        """The form as plain data — JSON-ready — for a front end, a service or an
        agent: ``ready``, ``complete``, the template's ``problems``, the
        ``diagnostics`` about the answers (each with the ``question`` it is about),
        and ``questions``: those reached first, in order, then the others, each with

        - ``id``, ``type``, ``label`` (its prompt, else its id), ``prompt``,
          ``declared``, ``choices``, ``currency``, ``unit``;
        - ``reached`` and ``blocking`` (a decision that stops assembly);
        - ``state``: ``answered`` (a valid answer), ``default`` (the default
          applies), ``invalid`` (an answer that is not valid; it counts as none)
          or ``unanswered``; ``answer`` (the answer given, else null), ``default``,
          and ``answer_text``, ``default_text`` as a person would type them;
        - ``problem``: why the answer is not valid, else null;
        - ``hint``, in words, and ``accepts``, as data (``Question.accepts``).
        """
        reached_ids = {question.id for question in self.questions}
        blocking = {question.id for question in self.blocking}
        order = [*self.questions, *(q for q in self._template.questions if q.id not in reached_ids)]
        questions = []
        for question in order:
            given = self._answers.get(question.id)
            if given is not None:
                state = "invalid" if question.problem(given) else "answered"
            else:
                state = "default" if question.default is not None else "unanswered"
            questions.append({
                "id": question.id,
                "type": question.type,
                "label": question.prompt or question.id,
                "prompt": question.prompt,
                "declared": question.declared,
                "reached": question.id in reached_ids,
                "blocking": question.id in blocking,
                "state": state,
                "answer": _jsonable(given),
                "answer_text": question.to_text(given),
                "default": question.default,
                "default_text": question.to_text(question.default),
                "choices": dict(question.choices),
                "currency": question.currency,
                "unit": question.unit,
                "problem": self.problem(question.id),
                "hint": question.hint,
                "accepts": question.accepts,
            })
        return {
            "ready": self.ready,
            "complete": self.complete,
            "problems": [diagnostic_dict(d) for d in self._template.problems],
            "diagnostics": [{**diagnostic_dict(d), "question": qid} for qid, d in self._pairs],
            "questions": questions,
        }

    def assemble(self) -> AssemblyResult:
        """Assemble the template with these answers (§T7.2), its linked translations with
        it, and check the result. Nothing is assembled while the template has ``problems``
        or an answer is in error; the result then holds the diagnostics alone."""
        template = self._template
        if template.problems:
            return AssemblyResult(diagnostics=list(template.problems))
        if not self.ready:
            return AssemblyResult(diagnostics=list(self.diagnostics))
        result = assemble(template._versions, self._resolved, template._name)
        result.diagnostics[:0] = self.diagnostics
        return result


def _build_form(template: Template, answers: Mapping[str, Any]) -> Form:
    given = dict(answers)
    file = answers.file if isinstance(answers, Answers) else ""
    lines = answers.lines if isinstance(answers, Answers) else {}
    by_id = {question.id: question for question in template.questions}
    pairs: list[tuple[str, Diagnostic]] = []

    def note(qid: str, rule: str, level: str, message: str) -> None:
        pairs.append((qid, Diagnostic(rule, level, message, line=lines.get(qid), file=file)))

    resolved = {question.id: question.default for question in template.questions if question.default is not None}
    invalid = set()
    for key, answer in given.items():
        qid = key if isinstance(key, str) else str(key)
        question = by_id.get(qid)
        if question is None:
            note(qid, "answer-unknown", "warning", f"the template has no question '{qid}'; the answer is ignored")
        elif answer is not None:
            problem = question.problem(answer)
            if problem:
                invalid.add(qid)
                resolved.pop(qid, None)
                note(qid, "answer-invalid", "error", f"the answer to the {question.type} question '{qid}' is not valid: {problem}")
                continue
            resolved[qid] = text = as_text(answer) or ""
            if question.type == "money":
                number, currency = split_value(text)
                if is_amount_ambiguous(number, currency or question.currency or ""):
                    note(qid, "money-amount-ambiguous", "warning", f"the point in '{number}' may stand between the thousands")
    asked = [place for place in reached(template._places, resolved) if place.question in by_id]
    reached_ids = list(dict.fromkeys(place.question for place in asked))
    needed = {place.question for place in asked if place.decision}
    questions = tuple(by_id[qid] for qid in reached_ids)
    unanswered = tuple(question for question in questions if question.id not in resolved)
    blocking = tuple(question for question in unanswered if question.id in needed or question.type in DECISIONS)
    for question in blocking:
        if question.id not in invalid:
            pairs.append((question.id, Diagnostic(
                "answer-missing", "error", f"the question '{question.id}' decides what the document says and has no answer",
                file=template._versions[0].analysis.check.main.name,
            )))
    diagnostics = tuple(d for _qid, d in pairs)
    ready = not template.problems and not any(d.level == "error" for d in diagnostics)
    return Form(
        questions=questions,
        unanswered=unanswered,
        blocking=blocking,
        unused=tuple(q.id for q in template.questions if given.get(q.id) is not None and q.id not in reached_ids),
        diagnostics=diagnostics,
        ready=ready,
        complete=ready and not unanswered,
        _template=template,
        _answers=given,
        _resolved=resolved,
        _pairs=tuple(pairs),
    )


def parse_template(
    text: str,
    *,
    resolve: LoadFile | None = None,
    document_root: str | os.PathLike[str] | None = None,
    path: str | os.PathLike[str] | None = None,
) -> Template:
    """A ``Template`` from its source *text*. *resolve* reads the files it is made of — a
    relative path, as for ``validate``, to the file's text, or ``None`` when there is none
    (``file_loader`` for files on disk). Without it they are read from the folder of *path*, where the template
    lies; without either, a template with such files is refused (``Template.problems``)."""
    return Template(text, resolve=resolve, document_root=document_root, path=path)


def load_template(path: str | os.PathLike[str], *, document_root: str | os.PathLike[str] | None = None) -> Template:
    """The ``Template`` in the file at *path*, with the files it is made of, read from
    beside it (``file_loader``). The file is read as written — byte order mark and line
    endings included — since assembly keeps every byte it does not edit (§T7.2). With a
    *document_root* (§2.3), files are also read from outside the template's folder, as far
    as they are within the root: ``{{include: ../shared/part.lgd}}``."""
    file = Path(path).absolute()
    return Template(
        file.read_bytes().decode("utf-8"),
        resolve=file_loader(file.parent, root=document_root),
        document_root=document_root,
        path=file,
    )


__all__ = [
    "AnswersError", "Form", "Question", "Template", "diagnostic_dict", "load_answers", "load_template",
    "parse_answers", "parse_template",
]

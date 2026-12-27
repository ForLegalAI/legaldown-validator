"""The checks of the frontmatter (§3, §16.6, §16.8, §16.10, §16.13, §T2)."""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from ..directives import Directive, lex_directive
from ..frontmatter import Value
from ..identifiers import is_identifier
from ..languages import ISO_639_1_CODES
from ..specification import SPEC_VERSION, parse_version
from ..values import (
    DURATION_UNITS,
    KNOWN_CURRENCIES,
    VALID_DURATION_UNITS,
    duration_problem,
    is_amount_ambiguous,
    is_number,
    is_valid_iso_date,
    money_problem,
    split_value,
    text_problem,
)
from .conditions import ALWAYS, DECISION_TYPES, VALUE_TYPES, Presence, parse_condition
from .content import fixed_by, format_message, path_message, placeholder_problems
from .parts import Anchor, Check, Part

LISTS = frozenset({"parties", "representatives", "attachments"})
MAPS = frozenset({"amends", "translations", "questions"})
_TEXTS = frozenset({"legaldown", "title", "subtitle", "language", "authoritative"})
_PARTY_TEXTS = frozenset({
    "id", "legal_name", "side", "signs", "type", "address", "identification_number", "date_of_birth",
})
_ATTACHMENT_TEXTS = frozenset({"id", "number", "title", "file", "when"})
PARTY_TYPES = ("legal_entity", "natural_person")
#: Words that other programs read as booleans or null (§T2).
EXCLUDED_IDS = frozenset({"y", "n", "yes", "no", "on", "off", "true", "false", "null"})
#: Where no placeholder may stand (§3.10): ``*`` is an entry of a list, or any key.
_STRUCTURAL = frozenset({
    ("legaldown",), ("language",), ("authoritative",), ("translations", "*"), ("amends", "file"),
    ("parties",), ("attachments",), ("amends",), ("translations",), ("questions",),
    ("parties", "*"), ("attachments", "*"), ("parties", "*", "representatives"),
    ("parties", "*", "representatives", "*"),
    ("parties", "*", "id"), ("parties", "*", "type"), ("parties", "*", "signs"),
    ("attachments", "*", "id"), ("attachments", "*", "when"), ("attachments", "*", "file"),
})
_BLANK_RE = re.compile(r"\{\{(placeholder|choose):")


@dataclass(slots=True)
class MetadataBlank:
    """A well-formed ``{{placeholder:}}`` in the frontmatter, by its offsets in the file."""

    directive: Directive
    value: Value
    path: tuple[Any, ...]
    line: int
    start: int
    end: int
    presence: Presence = ALWAYS


@dataclass(slots=True)
class AttachmentEntry:
    """An entry of ``attachments`` as the checks use it."""

    index: int
    value: Value
    line: int
    presence: Presence = ALWAYS
    #: Its texts, those that hold a placeholder, are of the wrong form or missing left out.
    texts: dict[str, str] = field(default_factory=dict)
    lines: dict[str, int] = field(default_factory=dict)
    #: The fields that hold a placeholder.
    blank: set[str] = field(default_factory=set)


class MetadataCheck:
    """Checks the frontmatter of the main file."""

    def __init__(self, check: Check, part: Part) -> None:
        self.check = check
        self.part = part
        self.source = part.file.source
        front = part.file.frontmatter
        self.root = front.root if front is not None and front.error is None else None
        self.blanks: list[MetadataBlank] = []
        self.with_blank: set[int] = set()
        self.attachments: list[AttachmentEntry] = []
        #: The ids of the parties, with their legal names; None when they cannot be known (§3.1, §16.13).
        self.parties: dict[str, str] | None = {}
        self.choices: list[int] = []

    def report(self, rule: str, line: int, message: str, *, level: str = "") -> None:
        self.check.report(rule, self.part, line, message, level=level)

    def run(self) -> None:
        file, front = self.part.file, self.part.file.frontmatter
        if front is not None and front.error is not None:
            self.parties = None
            self.report("frontmatter-invalid-yaml", front.error.line or 1, f"the frontmatter cannot be read: {front.error}")
            return
        if self.root is None or file.document.metadata.frontmatter_absent and not file.positioned:
            self.report("frontmatter-absent", 1, "the document has no frontmatter, and so no title or parties")
            return
        root = self.root
        self._find_blanks(root)
        self._version(root)
        self._forms(root)
        self._title(root)
        self._parties(root)
        self._languages(root)
        self._amends(root)
        self._attachments(root)

    # ── Placeholders and choices (§3.10) ──────────────────────────

    def _find_blanks(self, root: Value) -> None:
        for path, value, key in _scalars(root, ()):
            written = self.source[value.start:value.end]
            pattern = tuple(
                "*" if isinstance(each, int) or at == 1 and path[0] == "translations" else each
                for at, each in enumerate(path)
            )
            structural = key or path[:1] == ("questions",) or pattern in _STRUCTURAL
            end = value.start
            for match in _BLANK_RE.finditer(written):
                start = value.start + match.start()
                if start < end:
                    continue  # it is in the directive before it (§11.4)
                line = self.part.file.line_at(start)
                limit = self.source.find("\n", start)
                directive = lex_directive(self.source, start, value.end if limit < 0 else min(limit, value.end))
                end = directive.end
                self.with_blank.add(id(value))
                if match.group(1) == "choose":
                    self.report("choose-invalid", line, "'{{choose:}}' does not stand in frontmatter")
                    self.choices.append(line)
                elif structural or not value.quoted:
                    self.report("placeholder-in-structural-field", line, (
                        "a placeholder in frontmatter stands in a value within quotation marks" if not structural
                        else "a placeholder does not stand in a key or in a field that has to be concrete"
                    ))
                elif directive.malformed:
                    self.report("directive-malformed", line, f"'{{{{placeholder:}}}}' is malformed: {directive.malformed}")
                else:
                    self._blank(directive, value, path, line)

    def _blank(self, directive: Directive, value: Value, path: tuple[Any, ...], line: int) -> None:
        declared = self.check.questions.type(directive.positional or "")
        kind = declared if declared in VALUE_TYPES else directive.params.get("type", "text")
        for param in directive.unknown_params(effective_type=kind):
            self.report("directive-unknown-param", line, f"'{{{{placeholder:}}}}' has no parameter '{param}' here; it is ignored")
        for param, written in directive.curly_quoted():
            self.report("value-curly-quote", line, f"the value {param} begins with '{written[0]}'; values are quoted with '\"'")
        for rule, message, level in placeholder_problems(directive, kind or "text"):
            self.report(rule, line, message, level=level)
        self.blanks.append(MetadataBlank(directive, value, path, line, directive.start, directive.end))
        if len(path) == 3 and path[0] == "parties" and path[2] == "date_of_birth" and (
            kind != "date" or (directive.start, directive.end) != (value.start + 1, value.end - 1)
        ):
            self.report("date-of-birth-invalid", line, "a placeholder for a date of birth is the whole value and has type=date")

    def has_blank(self, value: Value | None) -> bool:
        return value is not None and id(value) in self.with_blank

    # ── Forms (§3.1, §16.13) ──────────────────────────────────────

    def _form(self, line: int, key: str, value: Value, expected: str) -> bool:
        """True if *value* is present and has the form *expected*; the other form is reported."""
        if value.kind == "none":
            return False
        if value.kind != expected:
            if not (value.kind == "text" and self.has_blank(value)):
                article = "a text" if expected == "text" else f"a {expected}"
                self.report("metadata-form-invalid", line, f"'{key}' is {article}, not a {value.kind}")
            return False
        return True

    def _forms(self, root: Value) -> None:
        for key, entry in root.entries.items():
            line, value = entry.key.line, entry.value
            if key in ("sides", "document_type"):
                now = (
                    "'parties', with 'side' where they are grouped" if key == "sides"
                    else "'signs: false' for each party that does not sign"
                )
                self.report("old-syntax", line, f"'{key}' is a form of an earlier version; write {now}")
            elif key in _TEXTS:
                self._form(line, key, value, "text")
            elif key in LISTS and key != "representatives":
                self._form(line, key, value, "list")
            elif key in MAPS and self._form(line, key, value, "map") and key == "translations":
                for language, each in value.entries.items():
                    self._form(each.key.line, language, each.value, "text")

    def _text(self, holder: Value, key: str) -> str | None:
        """The text of a field that can be judged: None when it is missing, has the wrong form or holds a blank."""
        value = holder.get(key)
        if value is None or value.kind != "text" or value.empty or self.has_blank(value):
            return None
        return value.text

    @staticmethod
    def _missing(holder: Value, key: str) -> bool:
        value = holder.get(key)
        return value is None or value.empty and value.kind in ("none", "text")

    @staticmethod
    def _line(holder: Value, key: str) -> int:
        entry = holder.entries.get(key)
        return holder.line if entry is None else entry.key.line

    # ── Fields of the document ────────────────────────────────────

    def _version(self, root: Value) -> None:
        declared = self._text(root, "legaldown")
        if declared is not None and is_newer(declared):
            self.report("legaldown-version-newer", self._line(root, "legaldown"), (
                f"the document is written for LegalDown {declared}; this validator implements {SPEC_VERSION}"
            ))

    def _title(self, root: Value) -> None:
        if self._missing(root, "title"):
            self.report("title-missing", self._line(root, "title"), "the document has no title")

    def _languages(self, root: Value) -> None:
        for key in ("language", "authoritative"):
            code = self._text(root, key)
            if code is not None and code not in ISO_639_1_CODES:
                self.report("language-code-invalid", self._line(root, key), f"'{code}' is no ISO 639-1 code")
        translations = root.get("translations")
        languages = {}
        if translations is not None and translations.kind == "map":
            languages = translations.entries
            for code, entry in languages.items():
                if code not in ISO_639_1_CODES and id(entry.key) not in self.with_blank:
                    self.report("language-code-invalid", entry.key.line, f"'{code}' is no ISO 639-1 code")
        authoritative = self._text(root, "authoritative")
        language = root.get("language")
        undecided = language is not None and language.kind != "none" and self._text(root, "language") is None or (
            translations is not None and translations.kind in ("text", "list")
        )
        if authoritative is not None and not undecided and authoritative != self._text(root, "language") and (
            authoritative not in languages
        ):
            self.report("authoritative-not-declared", self._line(root, "authoritative"), (
                f"'{authoritative}' is neither the document's language nor a key of 'translations'"
            ))

    # ── Parties (§3.3–§3.5) ───────────────────────────────────────

    def _parties(self, root: Value) -> None:
        parties = root.get("parties")
        if parties is None and "sides" in root.entries or parties is not None and parties.kind in ("text", "map"):
            self.parties = None
            return
        seen: dict[str, str] = {}
        known = True
        for party in parties.items if parties is not None else []:
            if party.kind != "map":
                known = False
                if not self.has_blank(party):
                    self.report("metadata-form-invalid", party.line, "an entry of 'parties' is a map")
                continue
            for key, entry in party.entries.items():
                if key == "label":
                    self.report("old-syntax", entry.key.line, (
                        "'label' of a party is a form of an earlier version; define a term in the text, "
                        "or write 'label=' in '{{party:}}'"
                    ))
                elif key in _PARTY_TEXTS:
                    self._form(entry.key.line, key, entry.value, "text")
                elif key == "representatives":
                    self._representatives(entry.key.line, entry.value)
            for key in ("id", "legal_name"):
                if self._missing(party, key):
                    self.report("metadata-field-missing", self._line(party, key), f"the party has no '{key}'")
            self._party_values(party)
            identifier = self._text(party, "id")
            if identifier is None:
                known = known and self._missing(party, "id")
                continue
            line = self._line(party, "id")
            if not is_identifier(identifier):
                self.report("party-id-format", line, format_message(identifier))
            if identifier in seen:
                self.report("party-id-duplicate", line, f"another party has the id '{identifier}'")
            else:
                name = party.get("legal_name")
                seen[identifier] = name.text if name is not None and name.kind == "text" else ""
        self.parties = seen if known else None

    def _party_values(self, party: Value) -> None:
        signs, kind, birth = (self._text(party, key) for key in ("signs", "type", "date_of_birth"))
        if signs is not None and signs not in ("true", "false"):
            self.report("metadata-form-invalid", self._line(party, "signs"), f"'signs' is true or false, not '{signs}'")
        if kind is not None and kind not in PARTY_TYPES:
            self.report("party-type-invalid", self._line(party, "type"), f"'{kind}' is no party type: write legal_entity or natural_person")
        if birth is not None and not is_valid_iso_date(birth):
            self.report("date-of-birth-invalid", self._line(party, "date_of_birth"), f"'{birth}' is no date in the form YYYY-MM-DD")

    def _representatives(self, line: int, value: Value) -> None:
        if not self._form(line, "representatives", value, "list"):
            return
        for person in value.items:
            if person.kind != "map":
                if not self.has_blank(person):
                    self.report("metadata-form-invalid", person.line, "an entry of 'representatives' is a map")
                continue
            for key in ("name", "title"):
                if key in person.entries:
                    self._form(person.entries[key].key.line, key, person.entries[key].value, "text")
            if self._missing(person, "name"):
                self.report("representative-name-empty", self._line(person, "name"), "the representative has no name")

    # ── Amendments (§3.8) ─────────────────────────────────────────

    def _amends(self, root: Value) -> None:
        amends = root.get("amends")
        if amends is None or amends.kind not in ("map", "none"):
            return
        if amends.kind == "none":
            return
        for key in ("title", "file"):
            if key in amends.entries:
                self._form(amends.entries[key].key.line, key, amends.entries[key].value, "text")
        if self._missing(amends, "title"):
            line = amends.entries["title"].key.line if "title" in amends.entries else self._line(root, "amends")
            self.report("amends-title-empty", line, "'amends' names no title")

    # ── Attachments (§3.9, §16.10) ────────────────────────────────

    def _attachments(self, root: Value) -> None:
        attachments = root.get("attachments")
        if attachments is None or attachments.kind != "list":
            return
        for index, value in enumerate(attachments.items):
            if value.kind != "map":
                if not self.has_blank(value):
                    self.report("metadata-form-invalid", value.line, "an entry of 'attachments' is a map")
                continue
            entry = AttachmentEntry(index, value, value.line)
            for key in value.entries:
                entry.lines[key] = value.entries[key].key.line
                if key in _ATTACHMENT_TEXTS and self._form(entry.lines[key], key, value.entries[key].value, "text"):
                    if self.has_blank(value.get(key)):
                        entry.blank.add(key)
                    elif (text := self._text(value, key)) is not None:
                        entry.texts[key] = text
            for key in ("id", "file"):
                if self._missing(value, key):
                    self.report("metadata-field-missing", entry.lines.get(key, value.line), f"the attachment has no '{key}'")
            if self._missing(value, "title"):
                self.report("attachment-title-empty", entry.lines.get("title", value.line), "the attachment has no title")
            self.attachments.append(entry)
            self._when(entry)
            self._number(entry)
            identifier = entry.texts.get("id")
            if identifier is not None:
                if is_identifier(identifier):
                    self.check.anchors.append(Anchor(
                        identifier, "attachment", self.part, entry.lines["id"], entry.presence
                    ))
                else:
                    self.report("anchor-format", entry.lines["id"], format_message(identifier))

    def _when(self, entry: AttachmentEntry) -> None:
        written = entry.texts.get("when")
        if written is None:
            value = entry.value.get("when")
            if value is not None and value.kind == "text" and not self.has_blank(value):
                self.report("condition-invalid", entry.lines["when"], "'when' holds no condition")
            return
        condition = parse_condition(written)
        known = condition is None or self.check.questions_known
        problem = self.check.questions.condition_problem(condition) if known else ""
        if problem:
            self.report("condition-invalid", entry.lines["when"], f"the condition '{written}' is not valid: {problem}")
            return
        if condition is not None:
            entry.presence = frozenset({condition})

    def _number(self, entry: AttachmentEntry) -> None:
        number, title = entry.texts.get("number"), entry.texts.get("title")
        if number and title and not contains_number(title, number.strip()):
            self.report("attachment-number-mismatch", entry.lines["number"], (
                f"the title '{title}' does not contain the number '{number.strip()}'"
            ))


def _scalars(value: Value, path: tuple[Any, ...]) -> Iterator[tuple[tuple[Any, ...], Value, bool]]:
    """Every text in *value* with its path, keys too (True), in the order of the source."""
    if value.kind == "text":
        yield path, value, False
    for index, item in enumerate(value.items):
        yield from _scalars(item, (*path, index))
    for key, entry in value.entries.items():
        yield (*path, key), entry.key, True
        yield from _scalars(entry.value, (*path, key))


def contains_number(text: str, number: str) -> bool:
    """True if *text* contains *number* with no digit or ASCII letter directly beside it (§3.9)."""
    def beside(char: str) -> bool:
        return char.isdecimal() or char.isascii() and char.isalpha()

    at = text.find(number)
    while at >= 0:
        end = at + len(number)
        if not beside(text[at - 1:at]) and not beside(text[end:end + 1]):
            return True
        at = text.find(number, at + 1)
    return False


def is_newer(declared: str) -> bool:
    """True if *declared*, a ``legaldown`` version, is newer than the one this package implements (§3.2)."""
    version, implemented = parse_version(declared.strip()), parse_version(SPEC_VERSION)
    return version is not None and implemented is not None and version > implemented


# ── Questions (§T2) ───────────────────────────────────────────────


def answer_problem(answer: str, kind: str, choices: tuple[str, ...], fixed: str | None) -> str:
    """Why *answer* is no answer to a question of type *kind* (§T7.1), or ``""``. *fixed*: the
    currency or unit (in the singular) that every placeholder of the question fixes, ``""``
    when they fix none, None when only some do."""
    if kind == "text":
        return text_problem(answer)
    if kind == "date":
        return "" if is_valid_iso_date(answer) else "it is no date in the form YYYY-MM-DD"
    if kind == "boolean":
        return "" if answer in ("true", "false") else "it is neither true nor false"
    if kind == "choice":
        return "" if answer in choices else f"it is none of {', '.join(choices)}"
    alone = is_number(answer)
    if kind == "money":
        if alone:
            return "" if fixed else "it has no currency"
        if money_problem(answer):
            return "it is no amount and currency, such as '48000.00 EUR'"
        currency = split_value(answer)[1] or ""
        if currency not in KNOWN_CURRENCIES:
            return f"'{currency}' is not a current ISO 4217 code"
        return ""
    if alone:
        if not fixed:
            return "it has no unit"
        return f"it is no number of {fixed}s" if duration_problem(f"{answer} {fixed}s") else ""
    return "it is no number and unit, such as '6 months'" if duration_problem(answer) else ""


def disagreement(answer: str, kind: str, fixed: set[str]) -> str:
    """Why a valid *answer* disagrees with what a placeholder fixes (§T7.2 step 1), or ``""``."""
    unit = split_value(answer)[1]
    if unit is None or not fixed or kind not in ("money", "duration"):
        return ""
    own = unit.removesuffix("s") if kind == "duration" and unit in VALID_DURATION_UNITS else unit
    return "" if fixed == {own} else f"the placeholder fixes {', '.join(sorted(fixed))}"


class QuestionsCheck:
    """Checks ``questions`` (question-invalid), once the uses of the placeholders are known."""

    def __init__(self, check: Check, metadata: MetadataCheck) -> None:
        self.check = check
        self.metadata = metadata

    def _invalid(self, line: int, message: str) -> None:
        self.metadata.report("question-invalid", line, message)

    def run(self, blanks: dict[str, list[tuple[Directive, str]]]) -> None:
        root = self.metadata.root
        value = root.get("questions") if root is not None else None
        if root is None:
            return
        if value is not None and value.kind == "map":
            if value.entries and value.flow:
                self._invalid(self.metadata._line(root, "questions"), "'questions' is written in block style, one key per line")
            for question, entry in value.entries.items():
                self._question(question, entry.key.line, entry.value, blanks.get(question, []))
        attachments = root.get("attachments")
        if self.check.is_template and attachments is not None and attachments.kind == "list" and attachments.items:
            line = self.metadata._line(root, "attachments")
            if attachments.flow or any(
                each.flow or each.kind == "map" and (next(iter(each.entries), "id") != "id" or not self._on_its_dash(each))
                for each in attachments.items
            ):
                self._invalid(line, "in a template, 'attachments' is written in block style, each entry beginning with '- id:'")

    def _on_its_dash(self, entry: Value) -> bool:
        """True if *entry*, of a list in block style, begins on the line of its ``-``."""
        file = self.metadata.part.file
        return file.source[file.starts[entry.line - 1]:entry.start].strip(" \t") == "-"

    def _question(self, question: str, line: int, value: Value, uses: list[tuple[Directive, str]]) -> None:
        if not is_identifier(question):
            self._invalid(line, format_message(question))
        elif question in EXCLUDED_IDS:
            self._invalid(line, f"'{question}' is no question id: other programs read it as a boolean or null")
        if value.kind != "map":
            self._invalid(line, f"the question '{question}' is not a map with a 'type'")
            return
        if any(each.flow and (each.entries or each.items) for _path, each in value.walk()):
            self._invalid(line, "'questions' is written in block style, one key per line")

        def at(key: str) -> int:
            return value.entries[key].key.line if key in value.entries else line

        written = value.get("type")
        kind = written.text if written is not None and written.kind == "text" else ""
        if kind not in VALUE_TYPES and kind not in DECISION_TYPES:
            self._invalid(line, (
                f"the question '{question}' has no type: write text, date, money, duration, boolean or choice"
            ))
            kind = ""
        prompt = value.get("prompt")
        if prompt is not None and prompt.kind in ("list", "map"):
            self._invalid(at("prompt"), "a 'prompt' is a text")
        choices = value.get("choices")
        ids: tuple[str, ...] = ()
        if kind == "choice":
            if choices is None or choices.kind != "map" or len(choices.entries) < 2:
                self._invalid(line, "a choice question has 'choices', a map of at least two values")
            else:
                ids = tuple(choices.entries)
                for choice, entry in choices.entries.items():
                    if not is_identifier(choice):
                        self._invalid(entry.key.line, format_message(choice))
                    elif choice in EXCLUDED_IDS:
                        self._invalid(entry.key.line, f"'{choice}' is no value: other programs read it as a boolean or null")
                    if entry.value.kind != "text" or entry.value.empty:
                        self._invalid(entry.key.line, f"the value '{choice}' has no label")
        elif choices is not None and kind:
            self._invalid(at("choices"), "only a choice question has 'choices'")
        self._default(value, kind, ids, at("default"), uses)

    def _default(
        self, value: Value, kind: str, choices: tuple[str, ...], line: int, uses: list[tuple[Directive, str]]
    ) -> None:
        default = value.get("default")
        if default is None or default.kind == "none" or not kind or kind == "choice" and not choices:
            return
        if default.kind != "text":
            self._invalid(line, "a default is a text, as an answer is")
            return
        if kind in ("money", "duration") and is_number(default.text) and not uses and self.check.fragments_unread:
            # A placeholder in an unread file may fix the currency or unit (§17.2).
            problems = [answer_problem(default.text, kind, (), unit) for unit in (DURATION_UNITS if kind == "duration" else ("EUR",))]
            if all(problems):
                self._invalid(line, f"the default '{default.text}' is no answer to a {kind} question: {problems[-1]}")
            return
        fixed = {found for directive, _kind in uses if (found := fixed_by(directive, kind))}
        every = bool(uses) and all(fixed_by(directive, kind) for directive, _kind in uses)
        problem = answer_problem(default.text, kind, choices, next(iter(fixed)) if every and len(fixed) == 1 else "")
        problem = problem or disagreement(default.text, kind, fixed)
        if problem:
            self._invalid(line, f"the default '{default.text}' is no answer to a {kind} question: {problem}")
        elif kind == "money":
            number, currency = split_value(default.text)
            if is_amount_ambiguous(number, currency or next(iter(fixed), "")):
                self.metadata.report("money-amount-ambiguous", line, f"the point in '{number}' may stand between the thousands")


__all__ = [
    "AttachmentEntry", "MetadataBlank", "MetadataCheck", "QuestionsCheck", "answer_problem", "contains_number",
    "disagreement", "path_message",
]

"""Validation result types."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal


@dataclass(slots=True)
class SectionIndexEntry:
    """A section's position in the document's numbered index.

    ``number`` is the decimal number (§13.1), counted from the document's
    shallowest heading level. A level a heading skips (heading-skip) counts
    as 1, so ``# A``, ``### B``, ``## C`` are 1, 1.1.1, 1.2: no two sections
    share a number, except alternatives and what they contain (§15.8).
    ``path`` joins the identifiers of the section and its ancestors.
    ``alternative`` is True when the section is an alternative to its
    preceding sibling — the section just before it at its level under the
    same parent — which has the same identifier and is never present
    together with it (§15.4), and so shares its number (§15.8)."""
    title: str
    identifier: str
    path: str
    level: int
    number: str
    alternative: bool = False


@dataclass(slots=True, frozen=True)
class Diagnostic:
    """A single validation finding.

    Carries the **stable rule id** defined by specification §16.1 — the only
    part of a diagnostic that is stable across implementations and spec
    revisions (§16.9) — plus the severity level and human-readable message,
    and where it is (§16.9): the file, and the line (from 1) of what it
    reports, which a document parsed from source has (``parse``)
    and one built from a dict has not (None). Compare diagnostics by their
    fields, not with one built without a line.

    ``file`` is the name of the document the finding is in (``Document.filename``),
    or, for a finding in an include fragment or attachment file that the validation
    read (``resolve=``, #35), the file's path from the directory of the document,
    normalised (``part.lgd``, ``schedules/a.lgd``). It is ``""`` for a document
    without a name.

    ``host_dependent`` is True only in a result of ``validate(fragment=True)``,
    for a finding that the document including the fragment may resolve by
    declaring or defining what the fragment uses (§12.2, §12.4): a party, a
    side, an attachment, a question, a section or a term. It is a property of
    how the fragment was validated, so two findings that differ only by it
    are different findings.
    """
    rule: str
    level: str  # "error" | "warning" | "info"
    message: str
    line: int | None = None
    file: str = ""
    host_dependent: bool = False


class Depends(Enum):
    """What a finding needs from outside the document to be settled; a finding
    that needs nothing is intrinsic (``None``, the default). Internal: the
    validator's own classification, which ``Diagnostic.host_dependent``
    publishes for a fragment (#39), and which a document whose frontmatter
    cannot be read uses to drop what that frontmatter might have declared (#43).
    The reason is always computed, whatever the mode."""

    #: A declaration in the frontmatter of the document that includes the
    #: fragment (§3): a party, a side, an attachment, a question.
    FRONTMATTER = "frontmatter"
    #: The including document's *body*, or what it imports (§7.5, §12.2): a
    #: section, anchor or definition that a ``{{ref:}}`` or ``{{term:}}`` of the
    #: fragment names, and the reference to a definition of the fragment that
    #: the host may make (def-unreferenced). Suppressing BODY would drop
    #: def-unreferenced as well as ref-broken and term-undefined.
    BODY = "body"


@dataclass(slots=True, frozen=True, kw_only=True)
class PlacedMarker:
    """A marker in body text that is in a marker position and applies in
    its document (§5.7, §15.3), as ``validate`` places it — the
    marker of a top-level paragraph or of a list item's first paragraph. A
    section's own marker is its ``Section.identifier`` and ``condition``.

    It is in fragment *fragment* of ``block_fragments(block)``, block
    *block* of the preamble (*section* None) or of section *section*, at
    *offset* in that fragment's text: ``text[offset:offset + len(source)]``
    is *source*. That text is the *field* of the block holding it: ``text``
    (a paragraph's or a definition's, a list item's first paragraph's), or
    ``suffix`` (the text after a ``{{ref:}}`` or ``{{term:}}`` lifted out of
    a paragraph). A fragment holds at most one placed marker, which ends it.
    In a list, *item* is the list item it marks, numbered in pre-order among
    all the list's items — an item before the items nested in it, empty ones
    included — as ``list_fragments`` numbers them; None elsewhere.

    *identifier* is the ``#id`` that applies: ``""`` for the marker of a
    paragraph holding only an ``{{include:}}``, whose ``#id`` is ignored
    (§12.2, *include_only*). Both are as written: an invalid one is
    reported (anchor-format, condition-invalid), so check the result's
    ``is_valid`` before relying on them. *line* is its line (§16.9), None
    for a document built in code or changed since it was parsed."""

    section: int | None
    block: int
    fragment: int
    offset: int
    source: str
    identifier: str
    condition: str
    field: Literal["text", "suffix"] = "text"
    item: int | None = None
    include_only: bool = False
    line: int | None = None


@dataclass(slots=True, frozen=True)
class Blank:
    """Every occurrence of one placeholder id — one logical blank (§10.7) — as
    validating the document resolved it. A tool that asks for the answers
    (a form, an interview) reads the blank's type and what it fixes here.

    ``type`` is the type the validator settled on: the effective type of its
    first occurrence with a valid one (§10.7, §15.2), ``text`` when none is
    written. It is None when no occurrence has a usable type: each is written
    with an invalid one (placeholder-type-invalid), or the id is a decision
    question's (placeholder-question-mismatch). ``fixed`` is the currency of
    a money blank, or the unit of a duration blank, that every occurrence
    fixes, and ``""`` when some occurrence fixes none, or the blank is not
    ``consistent``. ``consistent`` is False when its occurrences have
    different types, or fix two currencies or two units (both are
    placeholder-type-inconsistent); ``type`` is then the first one's.
    ``in_frontmatter`` is True when one of its occurrences is in the
    frontmatter (§3.10). An occurrence in a drafting note is none of these, and an
    id only notes use is no blank: assembly removes a note before anything is
    filled (§15.7.2, #112)."""
    id: str
    type: str | None
    fixed: str = ""
    in_frontmatter: bool = False
    consistent: bool = True


class Spot(int):
    """A line in a file of the combined document (``combined.CombinedLocator``): the line number, which
    carries the *file* it is in (a fragment's path) through the places that pass a line around, and the
    *instance* of the file (which of the places a fragment is included at, ``combined.Instance.number``), which
    tells a finding made once in each from one that is made twice in one. A line computed from it (``line + 2``)
    is in the same file. ``0`` is a file whose line is not known; it is falsy, as a line of None is.
    ``_Recorder`` turns it into the diagnostic's ``file`` and ``line``, so no ``Spot`` reaches a
    ``ValidationResult``."""
    file: str
    instance: int

    def __new__(cls, line: int | None, file: str, instance: int = 0) -> Spot:
        spot = super().__new__(cls, line or 0)
        spot.file = file
        spot.instance = instance
        return spot

    def __add__(self, other: int) -> Spot:  # type: ignore[override]
        return Spot(int(self) + other, self.file, self.instance)

    __radd__ = __add__

    def __sub__(self, other: int) -> Spot:  # type: ignore[override]
        return Spot(int(self) - other, self.file, self.instance)

    def __rsub__(self, other: int) -> Spot:  # type: ignore[override]
        return Spot(other - int(self), self.file, self.instance)


#: A diagnostic's line (from 1), or a function giving it, called only when a
#: diagnostic is recorded at it: finding a line costs more than knowing where.
Line = int | None | Callable[[], "int | None"]


@dataclass(slots=True)
class InlineValues:
    """The field-spec values the checks met, as written, in document order:
    ``dates`` are the date values alone, the others ``(value, qualifier)``.
    Placeholders of the frontmatter are among them, and a placeholder whose
    arguments are malformed is not."""
    dates: list[str] = field(default_factory=list)
    #: ``(amount, currency)``
    money: list[tuple[str, str]] = field(default_factory=list)
    #: ``(amount, unit)``
    durations: list[tuple[str, str]] = field(default_factory=list)
    #: ``(value, field type)``
    fields: list[tuple[str, str]] = field(default_factory=list)
    #: ``(placeholder id, type)``
    placeholders: list[tuple[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class DocumentIndex:
    """What validating a document resolved, besides what it found: the numbered
    sections, the display text the references resolve to, the values in the
    body, and the template facts. A renderer or a UI reuses it instead of
    deriving it again. Values and markers are as written: one that is invalid
    is reported in the diagnostics too, so check ``ValidationResult.is_valid``
    before relying on them."""
    #: The numbered section index, in document order (positionally paired with
    #: ``Document.sections``).
    sections: list[SectionIndexEntry] = field(default_factory=list)
    #: The sections by the identifier or path a ``{{ref:}}`` names. An anchor before the first heading of a file
    #: validated as an attachment's is in no section, and so in ``placed_markers`` alone.
    section_lookup: dict[str, SectionIndexEntry] = field(default_factory=dict)
    #: Display text, by definition id, party name, side name, attachment id.
    definition_lookup: dict[str, str] = field(default_factory=dict)
    party_lookup: dict[str, str] = field(default_factory=dict)
    side_lookup: dict[str, str] = field(default_factory=dict)
    attachment_lookup: dict[str, str] = field(default_factory=dict)
    values: InlineValues = field(default_factory=InlineValues)
    #: Whether the document is a template (§15.1): it declares questions,
    #: carries a condition, or holds a ``{{choose:}}``.
    is_template: bool = False
    #: The markers in body text that apply (``PlacedMarker``), in document
    #: order.
    placed_markers: list[PlacedMarker] = field(default_factory=list)
    #: The document's blanks (``Blank``), by placeholder id, in the order of
    #: their first occurrence outside a drafting note — frontmatter first. A document that is not a
    #: template has them too. A placeholder whose arguments or id are
    #: malformed is not among them (the diagnostics report it); one with no
    #: usable type is, with type None, and so is one that is not consistent
    #: (``Blank``).
    blanks: dict[str, Blank] = field(default_factory=dict)


@dataclass(slots=True, kw_only=True)
class ValidationResult:
    """Output of ``validate``: the diagnostics found, and the index built.

    ``diagnostics`` is the authoritative record (rule id + severity +
    message, §16.9); ``errors`` / ``warnings`` / ``infos`` are its messages by
    severity. ``index`` is everything else validating resolved (``DocumentIndex``).
    """
    diagnostics: list[Diagnostic] = field(default_factory=list)
    index: DocumentIndex = field(default_factory=DocumentIndex)
    def _messages(self, level: str) -> list[str]:
        return [d.message for d in self.diagnostics if d.level == level]

    @property
    def errors(self) -> list[str]:
        """The messages of the Error-level diagnostics."""
        return self._messages("error")

    @property
    def warnings(self) -> list[str]:
        """The messages of the Warning-level diagnostics."""
        return self._messages("warning")

    @property
    def infos(self) -> list[str]:
        """The messages of the Info-level diagnostics."""
        return self._messages("info")

    def rules(self, level: str | None = None) -> set[str]:
        """Rule ids present in the result, optionally filtered by *level*."""
        return {
            d.rule for d in self.diagnostics if level is None or d.level == level
        }

    @property
    def is_valid(self) -> bool:
        """True if no errors were found."""
        return not any(d.level == "error" for d in self.diagnostics)


@dataclass(frozen=True, slots=True)
class _Held:
    """A finding a ``_Recorder`` does not keep yet (``_Recorder.keep``): what makes it, its line not looked for."""
    rule: str
    level: str
    message: str
    line: Line
    depends: Depends | None
    file: str


@dataclass(slots=True)
class _Recorder(ValidationResult):
    """A ``ValidationResult`` as the validator builds it: it records the
    diagnostics, and what only the checks need. ``result()`` is what the
    caller gets."""
    #: The ``{{term:}}`` targets met, for the unreferenced-definition check.
    used_terms: set[str] = field(default_factory=set)
    #: The findings of these reasons are not recorded at all (``Depends``).
    suppress: frozenset[Depends] = frozenset()
    #: Whether the document is validated as a fragment: a finding with a
    #: reason is then ``host_dependent``, and is not otherwise.
    fragment: bool = False
    #: Whether the document was validated with its include fragments spliced in (§16.11): every include
    #: was followed into a fragment, and what the fragments and the document say across each other was judged.
    combined: bool = False
    #: The lines diagnostics are recorded at by default (``at``), innermost last.
    _lines: list[Line] = field(default_factory=list, repr=False, compare=False)
    #: Of each diagnostic (the same order), which place of a fragment it was made at, when its line is a line of
    #: one in the combined document (``Spot.instance``), else None. Kept only by the recorder of the combined
    #: pass, which is given a list (``merge_diagnostics`` reads it); None for any other.
    places: list[int | None] | None = field(default=None, repr=False, compare=False)
    #: Of each diagnostic (the same order, kept with *places*), whether it is final whatever else the document holds:
    #: a reference with no target, or one that is no identifier, which no declaration anywhere can settle (#141).
    unsettleable: list[bool] | None = field(default=None, repr=False, compare=False)
    #: The rules recorded, when not all are: the others are held, their line not looked for (``_Held``), until
    #: ``release`` makes them diagnostics (the pass over a document that is validated combined too keeps only
    #: ``combined.HOST_ONLY``, and releases the rest when no combined document is made after all, #141). None: every rule.
    keep: frozenset[str] | None = field(default=None, repr=False, compare=False)
    #: Whether a combined document was made and validated (``combined`` says whether it was complete).
    spliced: bool = False

    @contextmanager
    def at(self, line: Line) -> Iterator[None]:
        """Record the diagnostics made inside the block at *line*, unless
        they give their own."""
        self._lines.append(line)
        try:
            yield
        finally:
            self._lines.pop()

    def _record(
        self, rule: str, level: str, message: str, line: Line, depends: Depends | None, file: str = "",
        unsettleable: bool = False,
    ) -> None:
        found, place = self._diagnostic(rule, level, message, line, depends, file)
        self.diagnostics.extend(found)
        if self.places is not None:
            self.places.extend([place] * len(found))
        if self.unsettleable is not None:
            self.unsettleable.extend([unsettleable] * len(found))

    def _diagnostic(
        self, rule: str, level: str, message: str, line: Line, depends: Depends | None, file: str = "",
        *, fallback: bool = True,
    ) -> tuple[list[Diagnostic], int | None]:
        """The diagnostic ``_record`` makes, as a list of one, or of none when its
        reason is suppressed, with the place of the fragment it is at (``Spot``). *fallback*: a *line*
        of None is the line ``at`` gives."""
        if depends is not None and depends in self.suppress:
            return [], None  # before the line is looked for: a finding dropped costs nothing
        if line is None and fallback and self._lines:
            line = self._lines[-1]
        if self.keep is not None and rule not in self.keep:
            return [_Held(rule, level, message, line, depends, file)], None  # type: ignore[list-item]
        if callable(line):
            line = line()
        place = None
        if isinstance(line, Spot):  # a line in a fragment of the combined document: its file goes with it
            file, place, line = file or line.file, line.instance, int(line) or None
        found = Diagnostic(
            rule=rule, level=level, message=message, line=line, file=file,
            host_dependent=self.fragment and depends is not None,
        )
        return [found], place

    def error(
        self, rule: str, message: str, *, line: Line = None, depends: Depends | None = None, file: str = "",
        unsettleable: bool = False,
    ) -> None:
        """Record an Error-level diagnostic under stable rule id *rule*, at
        *line* (``at``); *depends* is what it needs from outside the document;
        *file* is the file it is in when that is not the document's own (a
        fragment the document includes, #35); *unsettleable*: nothing the document could hold
        elsewhere settles it (``_Recorder.unsettleable``)."""
        self._record(rule, "error", message, line, depends, file, unsettleable)

    def error_at(self, position: int, rule: str, message: str, *, line: Line = None) -> None:
        """Record an Error-level diagnostic as ``error`` does, but at *position* among the
        diagnostics recorded (``len(diagnostics)`` when the check came to it), for a
        finding that is decided after the checks that follow it in the document. It
        has the *line* it is given, None included, not the one ``at`` gives where it
        is recorded: that is not where the check came to it. Nothing may have
        removed or moved a diagnostic since *position* was taken."""
        found, place = self._diagnostic(rule, "error", message, line, None, fallback=False)
        self.diagnostics[position:position] = found
        if self.places is not None:
            self.places[position:position] = [place] * len(found)
        if self.unsettleable is not None:
            self.unsettleable[position:position] = [False] * len(found)

    def warning(
        self, rule: str, message: str, *, line: Line = None, depends: Depends | None = None, file: str = "",
        unsettleable: bool = False,
    ) -> None:
        """Record a Warning-level diagnostic under stable rule id *rule*, at
        *line* (``at``); *depends* is what it needs from outside the document;
        *file* is the file it is in when that is not the document's own (a
        fragment the document includes, #35); *unsettleable*: nothing the document could hold
        elsewhere settles it (``_Recorder.unsettleable``)."""
        self._record(rule, "warning", message, line, depends, file, unsettleable)

    def info(
        self, rule: str, message: str, *, line: Line = None, depends: Depends | None = None, file: str = "",
        unsettleable: bool = False,
    ) -> None:
        """Record an Info-level diagnostic under stable rule id *rule*, at
        *line* (``at``); *depends* is what it needs from outside the document;
        *file* is the file it is in when that is not the document's own (a
        fragment the document includes, #35); *unsettleable*: nothing the document could hold
        elsewhere settles it (``_Recorder.unsettleable``)."""
        self._record(rule, "info", message, line, depends, file, unsettleable)

    def release(self) -> dict[int, Diagnostic]:
        """Record every rule from now on, and make each finding held so far (``keep``) the diagnostic it is, in
        its place. Returned: of each, by the ``id`` of what was held, the diagnostic it now is, for a caller that
        holds one to find its place by (``error_at``)."""
        self.keep = None
        made: dict[int, Diagnostic] = {}
        for index, held in enumerate(self.diagnostics):
            if isinstance(held, _Held):
                (self.diagnostics[index],), _place = self._diagnostic(
                    held.rule, held.level, held.message, held.line, held.depends, held.file, fallback=False
                )
                made[id(held)] = self.diagnostics[index]
        return made

    def result(self) -> ValidationResult:
        """What was recorded, as the plain ``ValidationResult``."""
        return ValidationResult(diagnostics=self.diagnostics, index=self.index)

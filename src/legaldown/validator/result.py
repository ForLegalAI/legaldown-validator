"""Validation result types."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass(slots=True)
class SectionIndexEntry:
    """A section's position in the document's numbered index.

    ``number`` is the decimal number (§13.1), counted from the document's
    shallowest heading level. A level a heading skips (heading-skip) counts
    as 1, so ``# A``, ``### B``, ``## C`` are 1, 1.1.1, 1.2: no two sections
    share a number, except alternatives and what they contain (§T8).
    ``path`` joins the identifiers of the section and its ancestors.
    ``alternative`` is True when the section is an alternative to its
    preceding sibling — the section just before it at its level under the
    same parent — which has the same identifier and is never present
    together with it (§T4), and so shares its number (§T8)."""
    title: str
    identifier: str
    path: str
    level: int
    number: str
    alternative: bool = False
    #: The path of the included or attachment file it is in, ``""`` for the document itself.
    file: str = ""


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
    normalised (``part.lgd``, ``schedules/a.lgd``; ``./a:b.lgd`` keeps its ``./``,
    without which it would read as a URI). It is ``""`` for a document without a name.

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


@dataclass(slots=True, frozen=True, kw_only=True)
class PlacedMarker:
    """A marker in body text that is in a marker position and applies in
    its document (§5.7, §T3), as ``validate`` places it — the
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

    ``type`` is the type the validator settled on: its question's (§T3), else the type of
    its first occurrence with a valid one (§10.7), ``text`` when none is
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
    filled (§T7.2, #112)."""
    id: str
    type: str | None
    fixed: str = ""
    in_frontmatter: bool = False
    consistent: bool = True


@dataclass(slots=True)
class InlineValues:
    """The values of the document, its included files and its attachment files, as
    written and in document order. A malformed directive is not among them."""
    dates: list[str] = field(default_factory=list)
    #: ``10000 EUR``
    money: list[str] = field(default_factory=list)
    #: ``30 days``
    durations: list[str] = field(default_factory=list)
    #: ``(placeholder id, type)``: the type written, else its question's, else ``text``;
    #: those of the frontmatter first
    placeholders: list[tuple[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class DocumentIndex:
    """What validating a document resolved, besides what it found: the numbered
    sections, the display text the references resolve to, the values in the
    body, and the template facts. A renderer or a UI reuses it instead of
    deriving it again. Values and markers are as written: one that is invalid
    is reported in the diagnostics too, so check ``ValidationResult.is_valid``
    before relying on them."""
    #: The numbered sections of the document, its included files in place, then those of each
    #: LegalDown attachment file, numbered on their own (§13.8).
    sections: list[SectionIndexEntry] = field(default_factory=list)
    #: The sections by the identifier a ``{{ref:}}`` names; an item's or paragraph's anchor
    #: gives the section it stands in.
    section_lookup: dict[str, SectionIndexEntry] = field(default_factory=dict)
    #: Display text, by definition id (imported ones too, §7.5), party id and attachment id. An
    #: attachment's is its number, or else its title (§6.4).
    definition_lookup: dict[str, str] = field(default_factory=dict)
    party_lookup: dict[str, str] = field(default_factory=dict)
    attachment_lookup: dict[str, str] = field(default_factory=dict)
    values: InlineValues = field(default_factory=InlineValues)
    #: Whether the document is a template (§15): it declares questions,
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

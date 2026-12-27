"""What the checks of §16 and §T10 share: the files of a document (``Part``), what the
content check found in them, and the diagnostics recorded (``Check``)."""
from __future__ import annotations

import difflib
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Literal

from ..directives import Directive
from ..source import Item, Node, Section, SourceFile, Text
from .access import Access
from .conditions import ALWAYS, Condition, Presence, Questions
from .result import Diagnostic
from .rules import RULES


@dataclass(eq=False, slots=True)
class Part:
    """One file of the document: the main file, an included file, or a LegalDown attachment file (§12)."""

    file: SourceFile
    role: Literal["main", "include", "attachment"] = "main"
    #: The presence condition of its ``{{include:}}`` or of the attachment (§T3).
    presence: Presence = ALWAYS
    #: The level of the heading above it, None when it is not known (a fragment on its own).
    above: int | None = 0
    #: Whether it stands before the first heading of the main file, so that its own text
    #: before its first heading takes no anchors (§4.4).
    in_preamble: bool = False
    #: Its place among the files: 0 for the main file, 1 and the line of the ``{{include:}}``,
    #: or 2 and the number of the attachment.
    order: tuple[int, int] = (0, 0)
    #: The name of the file in diagnostics.
    name: str = ""
    #: The path of the file from the folder of the document, ``""`` for the document itself.
    path: str = ""
    #: The valid conditions, by the ``id`` of the ``Section``, ``Item`` or ``Node`` they belong to.
    conditions: dict[int, Condition] = field(default_factory=dict)
    #: The include paragraphs of a main file, by the ``id`` of the node.
    includes: dict[int, Include] = field(default_factory=dict)
    #: The index of the attachment, for an attachment file.
    attachment: int | None = None

    def presence_of(self, unit: Node | Item | Section | None) -> Presence:
        """The presence condition of a unit of this file, or of what stands in it (§T3)."""
        found = set(self.presence)
        section: Section | None = None
        while unit is not None and not isinstance(unit, Section):
            if id(unit) in self.conditions:
                found.add(self.conditions[id(unit)])
            section = unit.section if isinstance(unit, Node) else section
            unit = unit.parent
        section = unit if isinstance(unit, Section) else section
        while section is not None:
            if id(section) in self.conditions:
                found.add(self.conditions[id(section)])
            section = section.parent
        return frozenset(found)


@dataclass(eq=False, slots=True)
class Include:
    """A paragraph that is an ``{{include:}}`` (§12.1), and the file it brings in, when it was read."""

    node: Node
    directive: Directive
    line: int
    name: str = ""
    part: Part | None = None
    #: True when the file exists as far as is known, but was not read.
    unread: bool = False


@dataclass(eq=False, slots=True)
class Use:
    """A well-formed directive of the body in its place."""

    directive: Directive
    part: Part
    text: Text
    line: int
    presence: Presence
    in_note: bool

    @property
    def value(self) -> str:
        return self.directive.positional or ""


@dataclass(eq=False, slots=True)
class Anchor:
    """An identifier of the anchor namespace (§5.6). *automatic*: made from a heading's text (§5.3)."""

    identifier: str
    kind: Literal["section", "item", "paragraph", "attachment"]
    part: Part
    line: int
    presence: Presence
    automatic: bool = False
    unit: Section | Node | Item | None = None


@dataclass(eq=False, slots=True)
class Definition:
    identifier: str
    term: str
    automatic: bool
    part: Part
    line: int
    presence: Presence


@dataclass(slots=True)
class Unread:
    """A file that was not read, or not looked for (§17.2)."""

    name: str
    #: ``fragment`` (an included or LegalDown attachment file), ``linked`` (an earlier document or a
    #: translation), or ``existence`` (only whether it exists was not checked).
    kind: Literal["fragment", "linked", "existence"]
    line: int
    file: str
    order: tuple[int, int, int]
    #: Reported as an Error under the final option (§16.12).
    blocks_final: bool = False
    #: False for a file whose path already draws an Error (§17.2).
    mentioned: bool = True


#: The findings about a fragment on its own that the document using it may settle.
_HOST_DEPENDENT = frozenset({
    "ref-broken", "term-undefined", "attach-undeclared", "party-unknown", "condition-invalid", "choose-invalid",
    "def-unreferenced", "ref-targets-attachment", "condition-reference-unsafe",
})


class Check:
    """The state of one validation."""

    def __init__(self, access: Access, *, final: bool = False, standalone: bool = False) -> None:
        self.access = access
        self.final = final
        #: The document is a fragment validated without the document that uses it.
        self.standalone = standalone
        self.diagnostics: list[Diagnostic] = []
        self._order: list[tuple[int, int, int]] = []
        self.parts: list[Part] = []
        self.questions = Questions()
        self.is_template = False
        #: The declared version is newer than this implementation's: unknown directives are Warnings (§11.5).
        self.newer_version = False
        self.uses: list[Use] = []
        self.anchors: list[Anchor] = []
        self.definitions: list[Definition] = []
        self.unread: list[Unread] = []
        #: True when an included or attachment file was not read: it may declare or use anything (§17.2).
        self.fragments_unread = False
        self.suggestions = Suggestions()

    @property
    def main(self) -> Part:
        return self.parts[0]

    @property
    def questions_known(self) -> bool:
        """False when the frontmatter does not say which questions there are (§3.1): it cannot be read,
        or ``questions`` has the wrong form."""
        front = self.main.file.frontmatter
        if front is None:
            return True
        declared = front.root.get("questions")
        return front.error is None and (declared is None or declared.kind in ("none", "map"))

    def report(
        self, rule: str, part: Part, line: int | None, message: str, *, level: str = "", host: bool = False,
    ) -> None:
        """Record a finding in *part*. *host*: the document that uses a standalone fragment may settle it."""
        self.diagnostics.append(Diagnostic(
            rule=rule,
            level=level or RULES[rule],
            message=" ".join(message.splitlines()),  # one line each, whatever it quotes
            line=line if part.file.positioned else None,
            file=part.name,
            host_dependent=host and self.standalone and rule in _HOST_DEPENDENT,
        ))
        self._order.append((*part.order, line or 0))

    def sorted_diagnostics(self) -> list[Diagnostic]:
        """The findings by file, the main file first, and by line; each once."""
        order = sorted(range(len(self.diagnostics)), key=lambda n: (self._order[n][:2], self._order[n][2]))
        return list(dict.fromkeys(self.diagnostics[n] for n in order))

    def skip(
        self, name: str, kind: Literal["fragment", "linked", "existence"], part: Part, line: int, *,
        mentioned: bool = True,
    ) -> Unread:
        """Note a file that was not read (§17.2)."""
        place = self.position(part, line)
        found = Unread(name, kind, line, part.name, place, blocks_final=kind == "fragment", mentioned=mentioned)
        self.unread.append(found)
        self.fragments_unread = self.fragments_unread or kind == "fragment"
        return found

    def position(self, part: Part, line: int) -> tuple[int, int, int]:
        """The key of a place in document order (§5.5)."""
        role, number = part.order
        if role == 0:
            return line, 0, 0
        return (number, 1, line) if role == 1 else (sys.maxsize, number, line)

    def stream(self) -> Iterator[tuple[Part, Node]]:
        """The top-level blocks of the combined document in document order (§5.5): the
        content of each included file in place of its ``{{include:}}``."""
        main = self.main
        for node in main.file.top_level():
            include = main.includes.get(id(node))
            if include is not None and include.part is not None:
                yield from ((include.part, inner) for inner in include.part.file.top_level())
            else:
                yield main, node
        for part in self.parts[1:]:
            if part.role == "attachment":
                yield from ((part, node) for node in part.file.top_level())


class Suggestions:
    """The likely meaning of an identifier that nothing declares (§5.8). It is a help, so there is a
    limit to the work for one document: one with thousands of broken references gets it for the first of them."""

    #: How many pairs of identifiers are compared, and the length of the longest that is.
    COMPARISONS = 50_000
    LONGEST = 80

    def __init__(self) -> None:
        self._left = self.COMPARISONS
        self._known: dict[str, list[str]] = {}
        self._found: dict[tuple[str, str], str] = {}

    def similar(self, what: str, identifier: str, known: Iterable[str]) -> str:
        """The end of a message naming an identifier like *identifier* among *known*, or ``""``. *known*
        are all those of the kind *what*, the same at each call."""
        if (what, identifier) in self._found:
            return self._found[what, identifier]
        if what not in self._known:
            self._known[what] = sorted({each for each in known if len(each) <= self.LONGEST})
        candidates = self._known[what]
        if not identifier or len(identifier) > self.LONGEST or len(candidates) > self._left:
            return ""
        self._left -= len(candidates)
        close = difflib.get_close_matches(identifier, candidates, n=1, cutoff=0.7)
        self._found[what, identifier] = found = f"; did you mean '{close[0]}'?" if close else ""
        return found

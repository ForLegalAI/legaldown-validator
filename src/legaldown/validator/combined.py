"""The checks across the combined document (§12.2): identifiers, references,
definitions, blanks, questions, and the final check (§16.3–§16.5, §16.11, §16.12, §T10)."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property

from ..directives import Directive
from ..identifiers import generate_identifier, is_identifier
from ..source import Item, Node, Section
from .conditions import ALWAYS, DECISION_TYPES, VALUE_TYPES, Alternatives, Presence
from .content import PLACEHOLDER_TYPES, _hide_comments, fixed_by
from .metadata import EXCLUDED_IDS, MetadataBlank, MetadataCheck, QuestionsCheck, contains_number
from .parts import Anchor, Check, Definition, Part, Use


@dataclass(slots=True)
class Imported:
    """What an amendment imports from its earlier documents (§7.5)."""

    terms: dict[str, str] = field(default_factory=dict)
    #: The chain ends at a document whose definitions no tool can read.
    open_ended: bool = False
    #: The files of the chain that were not read.
    unread: list[object] = field(default_factory=list)


class CombinedCheck:
    def __init__(self, check: Check, metadata: MetadataCheck, imported: Imported | None = None) -> None:
        self.check = check
        self.metadata = metadata
        self.imported = imported
        self.questions = check.questions
        #: The places of each blank, those of the frontmatter first.
        self.blanks: dict[str, list[Blank]] = {}
        self._judged: dict[tuple[str, str, Presence], bool] = {}

    def run(self) -> None:
        if not self._files_known:
            self.check.fragments_unread = True  # nor is a file read that the frontmatter would name (§3.1)
        self._sections()
        self._anchors()
        self._definitions()
        self._blanks()
        self._references()
        self._usage()
        self._presences()
        self._text_after_includes()
        if self.check.final:
            self._final()

    # ── Anchors (§5.5, §5.6) ──────────────────────────────────────

    def _sections(self) -> None:
        """Collect the anchors of every file."""
        anchors = self.check.anchors
        for part in self.check.parts:
            for section in part.file.sections:
                marker = section.marker
                line = section.heading.start
                presence = part.presence_of(section)
                if marker.identifier and marker.well_formed:
                    anchors.append(Anchor(marker.identifier, "section", part, line, presence, unit=section))
                    continue
                title = section.text.text
                if section.text.markers.marker is not None:
                    title = title[:section.text.markers.span[0]]
                identifier, lossy = generate_identifier(title)
                if lossy:
                    self.check.report("anchor-lossy-slug", part, line, (
                        f"the automatic identifier '{identifier}' of the heading lost letters; write one with '{{#...}}'"
                    ))
                anchors.append(Anchor(identifier, "section", part, line, presence, automatic=True, unit=section))
            for unit, identifier, line in placed_anchors(part, self.check):
                kind = "item" if isinstance(unit, Item) else "paragraph"
                anchors.append(Anchor(identifier, kind, part, line, part.presence_of(unit), unit=unit))

    def _anchors(self) -> None:
        check = self.check
        # The anchors of each identifier so far: attachments, written ones and automatic ones, by presence.
        named: dict[tuple[str, str], dict[Presence, list[Anchor]]] = defaultdict(dict)
        presences: dict[tuple[str, str], Alternatives] = defaultdict(lambda: Alternatives(self.questions))

        def first(identifier: str, kind: str, presence: Presence) -> Anchor | None:
            """The first anchor of this kind that can appear together with a unit of *presence*."""
            found = presences[identifier, kind].together(presence)
            return None if found is None else named[identifier, kind][found][0]

        for anchor in sorted(
            check.anchors, key=lambda each: (each.kind != "attachment", *check.position(each.part, each.line))
        ):
            identifier, presence = anchor.identifier, anchor.presence
            if not self.questions.satisfiable(presence):
                continue  # (it never appears)
            kind = "automatic" if anchor.automatic else "attachment" if anchor.kind == "attachment" else "written"
            if kind != "automatic":
                attachment, other = first(identifier, "attachment", presence), first(identifier, "written", presence)
                if kind == "attachment" and attachment is not None:
                    check.report("attachment-id-duplicate", anchor.part, anchor.line, (
                        f"another attachment has the id '{identifier}'"
                    ))
                elif attachment is not None:
                    check.report("attachment-id-collision", attachment.part, attachment.line, (
                        f"the id '{identifier}' of the attachment is also that of a {anchor.kind} (line {anchor.line})"
                    ))
                if other is not None:
                    check.report("anchor-duplicate", anchor.part, anchor.line, (
                        f"the identifier '{identifier}' is already used at line {other.line}"
                        + (f" of {other.part.name}" if other.part is not anchor.part else "")
                    ))
            named[identifier, kind].setdefault(presence, []).append(anchor)
            presences[identifier, kind].add(presence)
        dropped = set()
        for anchor in check.anchors:
            if not anchor.automatic or not self.questions.satisfiable(anchor.presence):
                continue
            same = named[anchor.identifier, "automatic"]
            if (
                len(same[anchor.presence]) > 1
                or presences[anchor.identifier, "automatic"].together(anchor.presence, but=anchor.presence) is not None
                or first(anchor.identifier, "attachment", anchor.presence)
                or first(anchor.identifier, "written", anchor.presence)
            ):
                dropped.add(id(anchor))
                check.report("anchor-autogen-collision", anchor.part, anchor.line, (
                    f"the heading gets no identifier, because '{anchor.identifier}' is also that of another place; "
                    "write one with '{#...}' where something refers to it"
                ))
        check.anchors = [anchor for anchor in check.anchors if id(anchor) not in dropped]

    # ── Definitions (§7.2) ────────────────────────────────────────

    def _definitions(self) -> None:
        check = self.check
        written: dict[str, Alternatives] = defaultdict(lambda: Alternatives(self.questions))
        for each in check.definitions:
            if not each.automatic:
                written[each.identifier].add(each.presence)
        earlier: dict[tuple[str, bool], Alternatives] = defaultdict(lambda: Alternatives(self.questions))
        for each in check.definitions:
            identifier, presence = each.identifier, each.presence
            before = earlier[identifier, each.automatic]
            if before.together(presence) is not None:
                if each.automatic:
                    self._takes_no_identifier(each)
                else:
                    check.report("def-duplicate-id", each.part, each.line, (
                        f"another definition has the identifier '{identifier}'"
                    ))
            elif each.automatic and written[identifier].together(presence) is not None:
                self._takes_no_identifier(each)
            before.add(presence)
        if self.imported is not None:
            for each in check.definitions:
                if each.identifier in self.imported.terms:
                    check.report("amend-def-override", each.part, each.line, (
                        f"the definition replaces \"{self.imported.terms[each.identifier]}\" of an earlier document"
                    ))

    def _takes_no_identifier(self, each: Definition) -> None:
        self.check.report("def-autogen-collision", each.part, each.line, (
            f"the automatic identifier '{each.identifier}' is also that of another definition; write one"
        ))

    # ── References ────────────────────────────────────────────────

    def _references(self) -> None:
        check = self.check
        anchors, attachments, terms = (defaultdict[str, Alternatives](lambda: Alternatives(self.questions)) for _ in range(3))
        for anchor in check.anchors:
            (attachments if anchor.kind == "attachment" else anchors)[anchor.identifier].add(anchor.presence)
        for each in check.definitions:
            terms[each.identifier].add(each.presence)
        for identifier in self.imported.terms if self.imported is not None else ():
            terms[identifier].add(ALWAYS)
        numbers: dict[str, dict[str, None]] = defaultdict(dict)
        for entry in self.metadata.attachments:
            if (number := entry.texts.get("number", "").strip()) and "id" in entry.texts:
                numbers[entry.texts["id"]][number] = None
        for use in check.uses:
            name, value = use.directive.name, use.value
            if name == "ref":
                self._reference(use, anchors, "ref-broken", "section, item or paragraph", attachments)
            elif name == "term":
                self._reference(use, terms, "term-undefined", "definition")
            elif name == "attach" and (self._attachments_known or not is_identifier(value)):
                self._reference(use, attachments, "attach-undeclared", "attachment")
                label = use.directive.params.get("label", "")
                for number in numbers.get(value, ()) if label else ():
                    if not contains_number(label, number):
                        check.report("attachment-number-mismatch", use.part, use.line, (
                            f"the label '{label}' does not contain the number '{number}' of the attachment"
                        ))
                        break
            elif name == "party":
                self._party(use)

    def _known_of_attachments(self, key: str) -> bool:
        """False when the frontmatter does not say what each attachment has as its *key* (§3.1)."""
        if self.check.standalone:
            return True
        front = self.check.main.file.frontmatter
        if front is not None and front.error is not None:
            return False
        value = None if front is None else front.root.get("attachments")
        return value is None or value.kind in ("none", "list") and all(
            item.kind == "map" and (
                (found := item.get(key)) is None or found.kind in ("text", "none") and not self.metadata.has_blank(found)
            )
            for item in value.items
        )

    @cached_property
    def _attachments_known(self) -> bool:
        return self._known_of_attachments("id")

    @cached_property
    def _files_known(self) -> bool:
        return self._known_of_attachments("file")

    def _reference(
        self, use: Use, declared: dict[str, Alternatives], rule: str, what: str,
        attachments: dict[str, Alternatives] | None = None,
    ) -> None:
        check, value = self.check, use.value
        found = declared.get(value)
        if not found:
            if attachments and value in attachments:
                check.report("ref-targets-attachment", use.part, use.line, (
                    f"'{value}' is an attachment: write '{{{{attach: {value}}}}}'"
                ))
            elif rule != "attach-undeclared" and is_identifier(value) and (
                check.fragments_unread  # an unread file may declare it (§17.2)
                or rule == "ref-broken" and not self._attachments_known  # (ref-targets-attachment, if it is one)
                or rule == "term-undefined" and self._in_earlier_document(use)
            ):
                pass
            else:
                check.report(rule, use.part, use.line, (
                    f"no {what} has the identifier '{value}'" if value else f"'{{{{{use.directive.name}:}}}}' names no {what}"
                ) + check.suggestions.similar(rule, value, declared), host=True)
            return
        if use.in_note or self._safe(rule, value, found, use.presence):
            return
        if rule != "attach-undeclared" and check.fragments_unread:
            return
        check.report("condition-reference-unsafe", use.part, use.line, (
            f"for some answers, '{use.directive.source}' is present and the {what} '{value}' is not"
        ), host=True)

    def _safe(self, rule: str, identifier: str, declared: Alternatives, presence: Presence) -> bool:
        """``Questions.safe``, once for the references of one presence to one identifier."""
        if not self.questions.satisfiable(presence):
            return True
        # Its conditions on questions that no declaration tests make no difference.
        presence = frozenset(each for each in presence if each.question in declared.testing)
        key = (rule, identifier, presence)
        if key not in self._judged:
            self._judged[key] = self.questions.safe(declared, presence)
        return self._judged[key]

    def _in_earlier_document(self, use: Use) -> bool:
        """What an amendment says of a term that it does not find (§7.5)."""
        imported = self.imported
        if imported is None:
            return False
        if imported.unread:
            for each in imported.unread:
                each.blocks_final = True  # type: ignore[attr-defined]
            return True
        if imported.open_ended and use.directive.params.get("label"):
            self.check.report("amend-term-unresolvable", use.part, use.line, (
                f"'{use.value}' may be defined in the amended agreement, which is not read; the label is printed"
            ))
            return True
        return False

    def _party(self, use: Use) -> None:
        parties = {} if self.check.standalone else self.metadata.parties
        if parties is not None and use.value not in parties:
            self.check.report("party-unknown", use.part, use.line, (
                f"no party has the id '{use.value}'" if use.value else "'{{party:}}' names no party"
            ) + self.check.suggestions.similar("party", use.value, parties), host=True)

    # ── Blanks (§10.7, §T2) ───────────────────────────────────────

    def _blanks(self) -> None:
        check, questions = self.check, self.questions
        for found in self.metadata.blanks:
            self._add_blank(Blank(found.directive, check.main, found.line, False, frontmatter=found))
        for use in check.uses:
            if use.directive.name == "placeholder":
                self._add_blank(Blank(use.directive, use.part, use.line, use.in_note, use=use))
        for identifier, places in self.blanks.items():
            declared = questions.type(identifier)
            first: tuple[str, str] | None = None
            for place in places:
                written = place.directive.params.get("type")
                if declared in DECISION_TYPES:
                    check.report("placeholder-question-mismatch", place.part, place.line, (
                        f"'{identifier}' is a {declared} question, which a condition or '{{{{choose:}}}}' uses"
                    ))
                    continue
                if declared in VALUE_TYPES and written is not None and written != declared:
                    if written in PLACEHOLDER_TYPES:
                        check.report("placeholder-question-mismatch", place.part, place.line, (
                            f"the question '{identifier}' has the type {declared}, not {written}"
                        ))
                    continue
                kind = declared or written or "text"
                if kind not in PLACEHOLDER_TYPES:
                    continue
                fixed = fixed_by(place.directive, kind)
                if first is None:
                    first = kind, fixed
                elif kind != first[0]:
                    check.report("placeholder-type-inconsistent", place.part, place.line, (
                        f"'{identifier}' has the type {first[0]} elsewhere, and {kind} here"
                    ))
                elif fixed and first[1] and fixed != first[1]:
                    check.report("placeholder-type-inconsistent", place.part, place.line, (
                        f"'{identifier}' is fixed to {first[1]} elsewhere, and to {fixed} here"
                    ))
                elif fixed and not first[1]:
                    first = kind, fixed
            if check.is_template and check.questions_known and identifier in EXCLUDED_IDS and identifier not in questions.entries:
                check.report("question-invalid", places[0].part, places[0].line, (
                    f"'{identifier}' is no id for a blank of a template: other programs read it as a boolean or null"
                ))
        QuestionsCheck(check, self.metadata).run(
            {name: [(place.directive, "") for place in places] for name, places in self.blanks.items()}
        )

    def _add_blank(self, blank: Blank) -> None:
        identifier = blank.directive.positional or ""
        if is_identifier(identifier):
            self.blanks.setdefault(identifier, []).append(blank)

    # ── Unused declarations ───────────────────────────────────────

    def _usage(self) -> None:
        check = self.check
        if check.fragments_unread:
            return  # an unread file may hold the only use (§17.2)
        used: dict[str, set[str]] = defaultdict(set)
        for use in check.uses:
            if not use.in_note:
                used[use.directive.name].add(use.value)
        for each in check.definitions:
            if each.identifier not in used["term"]:
                check.report("def-unreferenced", each.part, each.line, (
                    f"no '{{{{term:}}}}' refers to \"{each.term}\" ('{each.identifier}')"
                ), host=True)
        if check.standalone:
            return
        for entry in self.metadata.attachments:
            identifier = entry.texts.get("id")
            if identifier is not None and is_identifier(identifier) and identifier not in used["attach"]:
                check.report("attachment-unreferenced", check.main, entry.lines["id"], (
                    f"no '{{{{attach:}}}}' refers to the attachment '{identifier}'"
                ))
        root = self.metadata.root
        questions = root.get("questions") if root is not None else None
        asked = used["choose"] | used["placeholder"] | {
            blank.directive.positional for blank in self.metadata.blanks
        } | {condition.question for part in check.parts for condition in part.conditions.values()} | {
            condition.question for entry in self.metadata.attachments for condition in entry.presence
        }
        for question, declared in questions.entries.items() if questions is not None and questions.kind == "map" else ():
            if question not in asked:
                check.report("question-unused", check.main, declared.key.line, f"nothing uses the question '{question}'")

    # ── Presence (§T4) ────────────────────────────────────────────

    def _presences(self) -> None:
        check, questions = self.check, self.questions
        if not check.is_template or not check.questions_known:
            return
        for part in check.parts:
            for unit, line in conditional_units(part):
                presence = part.presence_of(unit)
                if any(questions.broken(each.question) for each in presence):
                    continue  # (question-invalid says so)
                if not questions.satisfiable(presence):
                    check.report("condition-never-true", part, line, (
                        "no answers make this condition and those around it true, so the text can never appear"
                    ))

    # ── Text after an included file (§12.2) ───────────────────────

    def _text_after_includes(self) -> None:
        check = self.check
        open_include: tuple[Part, int] | None = None
        reported: set[int] = set()
        lines = {id(each.part): each.line for each in check.main.includes.values()}
        for part, node in check.stream():
            if part.role == "attachment":
                break
            include = check.main.includes.get(id(node)) if part is check.main else None
            if include is not None:
                if include.unread:
                    open_include = None  # it may contain a heading
                continue
            if node.kind == "section":
                open_include = None
            elif open_include is not None and open_include[0] is not part and _is_text(node):
                if id(open_include[0]) not in reported:
                    reported.add(id(open_include[0]))
                    check.report("include-text-after", check.main, open_include[1], (
                        "text follows the included file and would belong to its last section; "
                        "write it before the '{{include:}}' or in the file"
                    ))
                open_include = None
            if part.role == "include" and part is not check.main and node.kind == "section":
                open_include = part, lines[id(part)]

    # ── The final check (§16.12) ──────────────────────────────────

    def _final(self) -> None:
        check = self.check
        for blank in self.metadata.blanks:
            check.report("placeholder-unfilled", check.main, blank.line, f"the blank '{blank.directive.positional or ''}' is not filled")
        for use in check.uses:
            if use.directive.name == "placeholder":
                check.report("placeholder-unfilled", use.part, use.line, f"the blank '{use.value}' is not filled")
            elif use.directive.name == "choose":
                check.report("template-construct-present", use.part, use.line, "a '{{choose:}}' remains")
        root = self.metadata.root
        for line in self.metadata.choices:
            check.report("template-construct-present", check.main, line, "a '{{choose:}}' remains")
        if root is not None and "questions" in root.entries:
            check.report("template-construct-present", check.main, root.entries["questions"].key.line, "'questions' remains")
        for entry in self.metadata.attachments:
            when = entry.value.get("when")
            if when is not None and not when.empty:
                check.report("template-construct-present", check.main, entry.lines["when"], "a condition remains")
        for part in check.parts:
            for node in part.file.nodes():
                if node.note:
                    check.report("template-construct-present", part, node.start, "a drafting note remains")
                for text in node.texts:
                    marker = text.markers.marker
                    if marker is not None and marker.condition:
                        check.report("template-construct-present", part, text.line(text.markers.span[0]), "a condition remains")


@dataclass(slots=True)
class Blank:
    """One well-formed ``{{placeholder:}}``, in the body (*use*) or in the frontmatter."""

    directive: Directive
    part: Part
    line: int
    in_note: bool
    use: Use | None = None
    frontmatter: MetadataBlank | None = None


def _is_text(node: Node) -> bool:
    """Whether a block is text for include-text-after: not a comment, a drafting note or a rule."""
    if node.kind == "rule" or node.note:
        return False
    if node.kind == "html":
        return bool(_hide_comments(node.raw).strip())
    if node.kind == "paragraph":
        return bool(node.texts[0].scan.view.replace("\x01", "").strip())
    return True


def conditional_units(part: Part) -> list[tuple[Section | Item | Node, int]]:
    """The units of a file with a valid condition of their own, and the line of each one's marker."""
    found: list[tuple[Section | Item | Node, int]] = []
    if not part.conditions:
        return found
    for node in part.file.nodes():
        for text in node.texts:
            if text.markers.marker is None or not text.markers.marker.condition:
                continue
            unit: Section | Item | Node | None = node
            if node.kind == "section":
                unit = node.section
            elif isinstance(node.parent, Item):
                unit = node.parent
            if unit is not None and id(unit) in part.conditions:
                found.append((unit, text.line(text.markers.span[0])))
    return found


def placed_anchors(part: Part, check: Check) -> list[tuple[Node | Item, str, int]]:
    """The item and paragraph anchors of a file (§5.7): the unit, its identifier and the marker's line."""
    from .content import ContentCheck

    takes = ContentCheck(check, part).takes_anchors
    found: list[tuple[Node | Item, str, int]] = []
    for node in part.file.nodes():
        if node.kind != "paragraph" or node.quotes:
            continue
        text = node.texts[0]
        marker = text.markers.marker
        if marker is None or not marker.identifier or not marker.well_formed or not takes(node):
            continue
        unit: Node | Item = node
        if isinstance(node.parent, Item):
            if node.parent.first_paragraph is not text:
                continue
            unit = node.parent
        elif part.role == "main" and any(d.name == "include" and not d.malformed for d in text.scan.directives):
            continue
        found.append((unit, marker.identifier, text.line(text.markers.span[0])))
    return found

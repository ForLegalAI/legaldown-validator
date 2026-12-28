"""Other documents that a document names: the earlier documents of an amendment (§7.5)
and its linked translations (§14, §16.7, §T9)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import zip_longest
from typing import Any

from ..files import as_relative
from ..parser import parse
from ..source import Item, Node, Section, SourceFile
from .access import is_legaldown
from .combined import CombinedCheck, Imported, conditional_units
from .content import fixed_by, path_message
from .metadata import MetadataCheck
from .parts import Check, Part


@dataclass(slots=True)
class Linked:
    """A document read for another one: what its own validation collected."""

    check: Check
    metadata: MetadataCheck
    combined: CombinedCheck


def _read_linked(check: Check, name: str) -> Linked | None:
    """The document *name* with its files, or None when it is not read (§3.1: also when
    its frontmatter cannot be)."""
    from .reading import read_document

    text = check.access.read(name)
    if text is None:
        return None
    file = SourceFile("", name, document=parse(text, filename=name, on_frontmatter_error="keep"))
    if not file.readable:
        return None
    other = Check(check.access)
    metadata = read_document(other, Part(file, name=name, path=name))
    combined = CombinedCheck(other, metadata)
    combined.run()
    return Linked(other, metadata, combined)


#: A place in a document: the file and the line.
Spot = tuple[Part, int]


# ── Amendments ────────────────────────────────────────────────────


def import_definitions(check: Check, metadata: MetadataCheck) -> Imported | None:
    """The definitions that an amendment imports along its chain (§7.5), None for no amendment."""
    main = check.main
    root = metadata.root
    amends = root.get("amends") if root is not None else None
    if amends is None or amends.kind == "none":
        return None
    imported = Imported()
    file = amends.get("file") if amends.kind == "map" else None
    if amends.kind != "map" or file is not None and (file.kind in ("list", "map") or metadata.has_blank(file)):
        imported.unread.append(check.skip("", "linked", main, amends.line, mentioned=False))
        return imported
    if file is None or file.empty:
        imported.open_ended = True
        return imported
    line = amends.entries["file"].key.line
    path = file.text
    name = check.access.join(main.path, path)
    seen = {check.access.identity(check.access.join("", as_relative(main.file.name))) if not main.path else check.access.identity(main.path)}
    first = True
    while True:
        def unread(*, mentioned: bool = True, named: str = name) -> Imported:
            kind: Any = "linked" if is_legaldown(named) else "existence"
            found = check.skip(named, kind, main, line, mentioned=mentioned)
            if is_legaldown(named):
                imported.unread.append(found)
            else:
                imported.open_ended = True
            return imported

        if problem := check.access.problem(name, path):
            if first:
                check.report(problem, main, line, path_message(problem, path))
            return unread(mentioned=not first)
        identity = check.access.identity(name)
        if identity in seen:
            check.report("amends-cycle", main, line, f"the chain of amended documents returns to '{name}'")
            return imported
        seen.add(identity)
        found = check.access.look(name)
        if found == "outside":
            if first:
                check.report("path-outside-root", main, line, path_message("path-outside-root", path))
            return unread(mentioned=not first)
        if found == "missing":
            if first:
                check.report("amends-file-missing", main, line, check.access.absent(name, path))
            return unread(mentioned=is_legaldown(name))  # (for any other file it was looked for, and no more is asked)
        if not is_legaldown(name):
            imported.open_ended = True
            return unread() if found == "unread" else imported
        earlier = _read_linked(check, name) if found == "there" else None
        if earlier is None:
            return unread()
        for definition in earlier.check.definitions:
            imported.terms.setdefault(definition.identifier, definition.term)
        for each in earlier.check.unread:
            if each.kind == "fragment":
                imported.unread.append(check.skip(each.name, "linked", main, line))
        earlier_amends = earlier.metadata.root.get("amends") if earlier.metadata.root is not None else None
        if earlier_amends is None or earlier_amends.kind == "none":
            return imported
        next_file = earlier_amends.get("file") if earlier_amends.kind == "map" else None
        if next_file is None or next_file.kind != "text" or next_file.empty:
            imported.open_ended = True
            return imported
        path = next_file.text
        name = check.access.join(name, path)
        first = False


# ── Translations ──────────────────────────────────────────────────


class TranslationCheck:
    def __init__(self, check: Check, metadata: MetadataCheck, combined: CombinedCheck) -> None:
        self.check = check
        self.metadata = metadata
        self.own = Linked(check, metadata, combined)
        self.other = self.own
        self.root = metadata.root

    def run(self) -> None:
        root = self.root
        translations = root.get("translations") if root is not None else None
        if root is None or translations is None or translations.kind != "map" or not translations.entries:
            return
        check, main = self.check, self.check.main
        language, authoritative = self._code("language"), self._code("authoritative")
        if authoritative is not None and language is not None and language != authoritative:
            self._implicit(self.own)
        automatic = [self.own]
        read: dict[str, Linked] = {}  # by file: many languages can name one
        implicit = set()
        for code, entry in translations.entries.items():
            if entry.value.kind != "text" or self.metadata.has_blank(entry.value):
                continue
            line, path = entry.key.line, entry.value.text
            name = check.access.join(main.path, path)
            if problem := check.access.problem(name, path) if path.strip() else "":
                check.report(problem, main, line, path_message(problem, path))
                continue
            found = check.access.look(name) if path.strip() else "missing"
            if found == "there" and check.access.read(name) is None:
                found = "missing"  # (it is not UTF-8, §2.1)
            if found == "outside":
                check.report("path-outside-root", main, line, path_message("path-outside-root", path))
                continue
            if found == "missing":
                check.report("translation-file-missing", main, line, check.access.absent(name, path))
            identity = check.access.identity(name)
            earlier = read.get(identity)
            linked = earlier or (_read_linked(check, name) if found == "there" else None)
            if linked is None:
                check.skip(name, "linked", main, line)
                continue
            for each in linked.check.unread:
                if each.kind == "fragment" and each.mentioned:
                    check.skip(each.name, "linked", main, line)
            if authoritative is not None and code != authoritative and identity not in implicit:
                implicit.add(identity)
                self._implicit(linked)
            if earlier is None:
                read[identity] = linked
                automatic.append(linked)
                self._compare(linked)
        if "authoritative" not in root.entries:
            for linked in automatic:
                for part, at, what in automatic_places(linked)[:1]:
                    check.report("translation-authoritative-absent", self._place(linked, part), at, (
                        f"{what} has an automatic identifier, and no version is declared 'authoritative' to take it from; "
                        "write the identifiers of all headings and definitions"
                    ))

    def _place(self, linked: Linked, part: Part) -> Part:
        """*part* as diagnostics name it: a file of a linked document by its path."""
        return part if linked is self.own else Part(part.file, part.role, order=(3, 0), name=part.path, path=part.path)

    def _code(self, key: str) -> str | None:
        value = self.root.get(key) if self.root is not None else None
        return value.text if value is not None and value.kind == "text" and value.text else None

    def _implicit(self, linked: Linked) -> None:
        """Automatic identifiers in a translation (translation-implicit-id)."""
        for part, line, what in automatic_places(linked):
            self.check.report("translation-implicit-id", self._place(linked, part), line, (
                f"{what} of a translation has no identifier of its own"
            ))

    def _differs(self, rule: str, places: tuple[Spot | None, Spot | None], message: str) -> None:
        """Report a difference in the linked document, or here where only this one has the place."""
        own, other = places
        if other is not None:
            linked, spot = self.other, other
        elif own is not None:
            linked, spot = self.own, own
        else:
            linked, spot = self.other, (self.other.check.main, 1)
        self.check.report(rule, self._place(linked, spot[0]), spot[1], message)

    def _compare(self, linked: Linked) -> None:
        self.other = other = linked
        own = self.own
        sets = [languages(each.metadata) for each in (own, other)]
        if sets[0] != sets[1]:
            keys = other.metadata.root.entries if other.metadata.root is not None else {}
            translations = other.metadata.root.get("translations") if other.metadata.root is not None else None
            named = translations.entries if translations is not None and translations.kind == "map" else {}
            line = next((entry.key.line for code, entry in named.items() if code not in sets[0]), None)
            line = line or next((keys[key].key.line for key in ("translations", "language") if key in keys), 1)
            self._differs("translation-language-set-mismatch", (None, (other.check.main, line)), (
                f"the linked documents declare the languages {', '.join(sorted(sets[0]))} "
                f"and {', '.join(sorted(sets[1])) or 'none'}"
            ))
        entries = [
            [(entry.texts.get("id", ""), (each.check.main, entry.lines.get("id", entry.line))) for entry in each.metadata.attachments]
            for each in (own, other)
        ]
        for one, two in zip_longest(*entries):
            if one is None or two is None or one[0] != two[0]:
                self._differs("translation-anchor-mismatch", (one and one[1], two and two[1]), (
                    "the linked documents declare other attachment ids, or in another order"
                ))
                break
        complete = not any(each.kind == "fragment" for each in (*own.check.unread, *other.check.unread))
        self._headings(complete)
        if not complete:
            return
        self._definitions()
        self._positions()
        if any(each.check.is_template or each.combined.blanks for each in (own, other)):
            for places, message in template_differences(own, other):
                self._differs("translation-template-mismatch", places, message)

    def _headings(self, complete: bool) -> None:
        shapes = [_shape(each) for each in (self.own, self.other)]
        for key in shapes[0].keys() & shapes[1].keys():
            if key is None and not complete:
                continue
            for one, two in zip_longest(shapes[0][key], shapes[1][key]):
                places = one and one[2], two and two[2]
                if one is None or two is None or one[0] != two[0]:
                    self._differs("translation-hierarchy-mismatch", places, (
                        "the linked documents have other headings from here on"
                    ))
                    break
                if one[1] != two[1]:
                    self._differs("translation-anchor-mismatch", places, (
                        f"the heading has the identifier '{two[1]}', and '{one[1]}' in the other language"
                    ))

    def _definitions(self) -> None:
        declared = [
            {each.identifier: (each.part, each.line) for each in reversed(linked.check.definitions)}
            for linked in (self.own, self.other)
        ]
        for identifier in declared[0].keys() ^ declared[1].keys():
            self._differs("translation-def-mismatch", (declared[0].get(identifier), declared[1].get(identifier)), (
                f"the definition '{identifier}' has no counterpart in the other language"
            ))

    def _positions(self) -> None:
        places = [_places(each) for each in (self.own, self.other)]
        reported = set()
        for key in places[0].keys() & places[1].keys():
            (one, spot), (two, _other) = places[0][key], places[1][key]
            if one != two and key[0] not in reported:
                reported.add(key[0])
                self._differs("translation-position-mismatch", (spot, None), (
                    f"the anchor '{key[0]}' stands in another place than in the other language"
                ))


def languages(metadata: MetadataCheck) -> set[str]:
    root = metadata.root
    found = set()
    if root is not None:
        own, others = root.get("language"), root.get("translations")
        if own is not None and own.kind == "text" and own.text:
            found.add(own.text)
        if others is not None and others.kind == "map":
            found |= set(others.entries)
    return found


def automatic_places(linked: Linked) -> list[tuple[Part, int, str]]:
    """The headings and definitions without an identifier of their own."""
    found = [
        (part, section.heading.start, "the heading")
        for part in linked.check.parts for section in part.file.sections
        if not (section.marker.identifier and section.marker.well_formed)
    ]
    for part in linked.check.parts:
        for node in part.file.nodes():
            for text in node.texts:
                found += [
                    (part, text.line(anchor.directive.start), "the definition")
                    for anchor in text.definitions if anchor.directive.positional is None and anchor.term is not None
                ]
    return found


def _shape(linked: Linked) -> dict[str | None, list[tuple[int, str, Spot]]]:
    """The headings of the document (None) and of each attachment file (its id): level, identifier and place."""
    identifiers = {id(anchor.unit): anchor.identifier for anchor in linked.check.anchors if anchor.kind == "section"}
    found: dict[str | None, list[tuple[int, str, Spot]]] = {None: []}
    counts: dict[str, int] = defaultdict(int)
    entries = {entry.index: entry.texts.get("id", "") for entry in linked.metadata.attachments}
    for part in linked.check.parts:
        if part.role == "attachment":
            name = entries.get(part.attachment or 0, "")
            counts[name] += 1
            part_key: str | None = name if counts[name] == 1 else f"{name}/{counts[name]}"
            found[part_key] = [
                (s.level, identifiers.get(id(s), ""), (part, s.heading.start)) for s in part.file.sections
            ]
    for part, node in linked.check.stream():
        if part.role != "attachment" and node.kind == "section" and node.section is not None:
            found[None].append((node.level, identifiers.get(id(node.section), ""), (part, node.start)))
    return found


def _places(linked: Linked) -> dict[tuple[str, frozenset[Any]], tuple[tuple[Any, ...], Spot]]:
    """Where each item and paragraph anchor stands (§14.2), by its identifier and condition."""
    found: dict[tuple[str, frozenset[Any]], tuple[tuple[Any, ...], Spot]] = {}
    section: Any = None
    count = {"paragraph": 0, "list": 0}
    where: dict[int, tuple[Any, ...]] = {}
    number = 0
    current_part = None
    for part, node in linked.check.stream():
        if part is not current_part:
            if part.role == "attachment":
                section, count, number = ("attachment", part.attachment), {"paragraph": 0, "list": 0}, 0
            current_part = part
        if node.kind == "section":
            number += 1
            section = (section[0], section[1], number) if section and section[0] == "attachment" else ("body", None, number)
            count = {"paragraph": 0, "list": 0}
        elif node.kind == "paragraph" and _is_paragraph(node):
            count["paragraph"] += 1
            where[id(node)] = (section, "paragraph", count["paragraph"])
        elif node.is_list:
            count["list"] += 1
            _item_places(node, (section, "list", count["list"]), where)
    for anchor in linked.check.anchors:
        if anchor.kind in ("item", "paragraph") and id(anchor.unit) in where:
            own = anchor.part.conditions.get(id(anchor.unit))
            found.setdefault((anchor.identifier, frozenset([own] if own else [])), (
                where[id(anchor.unit)], (anchor.part, anchor.line)
            ))
    return found


def _is_paragraph(node: Node) -> bool:
    return bool(node.texts[0].scan.view.replace("\x01", "").strip())


def _item_places(node: Node, place: tuple[Any, ...], where: dict[int, tuple[Any, ...]]) -> None:
    for index, item in enumerate(node.items, 1):
        where[id(item)] = (*place, index)
        lists = [inner for inner in item.nodes if inner.is_list]
        for at, inner in enumerate(lists, 1):
            _item_places(inner, (*place, index, *((at,) if len(lists) > 1 else ())), where)


# ── Linked templates (§T9) ────────────────────────────────────────


def template_differences(own: Linked, other: Linked) -> Iterator[tuple[tuple[Spot | None, Spot | None], str]]:
    """What linked templates must share and do not, and where."""
    for of, message in (
        (_questions, "the question '{}' has another type, other choices or another default in the other language"),
        (_placeholders, "the blank '{}' has another type, currency or unit in the other language, or is only in one"),
        (_unit_conditions, "'{}' has other conditions in the other language"),
        (_ordered_conditions, "the unit has another condition in the other language"),
        (_definition_presences, "the definition '{}' has other conditions in the other language"),
        (_choices, "the '{{{{choose:}}}}' has other answers in the other language, or is only in one"),
    ):
        one, two = of(own), of(other)
        for key in [*one, *(key for key in two if key not in one)]:
            values = one.get(key), two.get(key)
            if of is _definition_presences and None in values:
                continue  # (translation-def-mismatch says it)
            if values[0] is None or values[1] is None or values[0][0] != values[1][0]:
                yield (values[0] and values[0][1], values[1] and values[1][1]), message.format(key)
    for linked, places in ((own, (1, 0)), (other, (0, 1))):
        for spot in _unanchored(linked):
            yield (spot if places[0] else None, spot if places[1] else None), (
                "a conditional paragraph or list item of a linked template has an identifier of its own"
            )


def _questions(linked: Linked) -> dict[Any, tuple[Any, Spot]]:
    questions, root = linked.check.questions, linked.metadata.root
    declared = root.get("questions") if root is not None else None
    found = {}
    for name, entry in questions.entries.items():
        if isinstance(entry, dict) and declared is not None:
            default, kind = entry.get("default"), questions.type(name)
            shared = kind, frozenset(questions.answers(name)), default is not None if kind == "text" else default
            found[name] = shared, (linked.check.main, declared.entries[name].key.line)
    return found


def _placeholders(linked: Linked) -> dict[Any, tuple[Any, Spot]]:
    found = {}
    for name, places in linked.combined.blanks.items():
        used = [place for place in places if not place.in_note]
        if not used:
            continue
        declared = linked.check.questions.type(name)
        kinds = {declared or place.directive.params.get("type", "text") for place in used}
        fixed = {fixed_by(place.directive, kind) for place in used for kind in kinds} - {""}
        found[name] = (kinds, fixed), (used[0].part, used[0].line)
    return found


def _unit_conditions(linked: Linked) -> dict[Any, tuple[Any, Spot]]:
    """The conditions on the units of each identifier that has any."""
    named: dict[Any, tuple[set[Any], Spot]] = {}
    for anchor in linked.check.anchors:
        own = anchor.part.conditions.get(id(anchor.unit))
        conditions = frozenset(anchor.presence if anchor.kind == "attachment" else [own] if own else [])
        named.setdefault(anchor.identifier, (set(), (anchor.part, anchor.line)))[0].add(conditions)
    return dict(named)


def _ordered_conditions(linked: Linked) -> dict[Any, tuple[Any, Spot]]:
    """The conditions of the units that take no identifier, by their place in order."""
    found: dict[Any, tuple[Any, Spot]] = {}
    counts: dict[Any, int] = defaultdict(int)
    for part in linked.check.parts:
        for unit, line in conditional_units(part):
            if isinstance(unit, (Node, Item)) and _carries_none(part, unit):
                section = _section_of(unit)
                within = part.attachment, None if section is None else section.index
                counts[within] += 1
                found[*within, counts[within]] = part.conditions[id(unit)], (part, line)
    return found


def _definition_presences(linked: Linked) -> dict[Any, tuple[Any, Spot]]:
    found: dict[Any, tuple[set[Any], Spot]] = {}
    for each in linked.check.definitions:
        found.setdefault(each.identifier, (set(), (each.part, each.line)))[0].add(each.presence)
    return dict(found)


def _choices(linked: Linked) -> dict[Any, tuple[Any, Spot]]:
    """The ``{{choose:}}`` directives, by their question and number."""
    found: dict[Any, tuple[Any, Spot]] = {}
    counts: dict[str, int] = defaultdict(int)
    for use in linked.check.uses:
        if use.directive.name == "choose" and not use.in_note:
            counts[use.value] += 1
            found[use.value, counts[use.value]] = frozenset(use.directive.params), (use.part, use.line)
    return found


def _section_of(unit: Node | Item) -> Section | None:
    node = unit.parent if isinstance(unit, Item) else unit
    return node.section


def _carries_none(part: Part, unit: Node | Item) -> bool:
    """True for a unit that takes no anchor: in the preamble, or an include."""
    if isinstance(unit, Node) and id(unit) in part.includes:
        return True
    return part.role == "main" and _section_of(unit) is None


def _unanchored(linked: Linked) -> list[Spot]:
    found = []
    for part in linked.check.parts:
        for unit, line in conditional_units(part):
            if isinstance(unit, Section) or _carries_none(part, unit):
                continue
            text = unit.first_paragraph if isinstance(unit, Item) else unit.texts[0]
            if text is not None and text.markers.marker is not None and not text.markers.marker.identifier:
                found.append((part, line))
    return found

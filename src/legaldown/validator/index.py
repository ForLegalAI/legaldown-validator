"""The lookup indices of a validated document (``DocumentIndex``)."""
from __future__ import annotations

from ..definitions import block_fragments, list_fragments
from ..inline import Directive, scan
from ..markdown import strip_comments
from ..markers import read_markers
from ..models import LIST_KINDS, Block
from ..source import Item, Node
from .combined import CombinedCheck
from .conditions import DECISION_TYPES, VALUE_TYPES
from .content import PLACEHOLDER_TYPES, ContentCheck, fixed_by
from .parts import Check, Part
from .result import Blank, DocumentIndex, PlacedMarker, SectionIndexEntry


def build_index(check: Check, combined: CombinedCheck) -> DocumentIndex:
    index = DocumentIndex(is_template=check.is_template)
    _sections(check, index)
    metadata = combined.metadata
    if combined.imported is not None:
        index.definition_lookup.update(combined.imported.terms)
    own: dict[str, str] = {}
    for definition in check.definitions:
        own.setdefault(definition.identifier, definition.term)
    index.definition_lookup.update(own)
    index.party_lookup.update(metadata.parties or {})
    for entry in metadata.attachments:
        if "id" in entry.texts:
            shown = [value.text.strip() for key in ("number", "title") if (value := entry.value.get(key)) is not None and value.kind == "text" and value.text.strip()]
            index.attachment_lookup.setdefault(entry.texts["id"], shown[0] if shown else entry.texts["id"])
    for name, places in combined.blanks.items():
        used = [place for place in places if not place.in_note]
        if not used:
            continue
        declared = check.questions.type(name)
        kinds = [declared or place.directive.params.get("type", "text") for place in used]
        usable = [kind for kind in kinds if kind in PLACEHOLDER_TYPES]
        kind = None if declared in DECISION_TYPES or not usable else usable[0]
        fixed = [fixed_by(place.directive, kind) for place in used] if kind else []
        consistent = len(set(usable)) <= 1 and len(set(fixed) - {""}) <= 1
        index.blanks[name] = Blank(
            id=name,
            type=kind,
            fixed=fixed[0] if fixed and consistent and all(fixed) else "",
            in_frontmatter=any(place.frontmatter is not None for place in used),
            consistent=consistent,
        )
    for blank in metadata.blanks:
        index.values.placeholders.append((blank.directive.positional or "", _type(blank.directive, combined)))
    for use in check.uses:
        if use.directive.name == "date":
            index.values.dates.append(use.value)
        elif use.directive.name == "money":
            index.values.money.append(use.value)
        elif use.directive.name == "duration":
            index.values.durations.append(use.value)
        elif use.directive.name == "placeholder":
            index.values.placeholders.append((use.value, _type(use.directive, combined)))
    index.placed_markers = _placed(check, check.main)
    return index


def _type(directive: Directive, combined: CombinedCheck) -> str:
    """The type of a placeholder: the one written, else its question's (§T3), else ``text``."""
    declared = combined.questions.type(directive.positional or "")
    return directive.params.get("type") or (declared if declared in VALUE_TYPES else "text") or "text"


def _sections(check: Check, index: DocumentIndex) -> None:
    """Number the sections of the combined document (§13.1); an attachment file's on their own (§13.8)."""
    identifiers = {id(anchor.unit): anchor.identifier for anchor in check.anchors if anchor.kind == "section"}
    counts: list[int] = []
    parents: list[SectionIndexEntry] = []
    previous: dict[tuple[int, ...], tuple[SectionIndexEntry, frozenset[object]]] = {}
    attachment: Part | None = None
    for part, node in check.stream():
        if part.role == "attachment" and part is not attachment:
            attachment, counts, parents, previous = part, [], [], {}
        if node.kind != "section" or node.section is None:
            continue
        section = node.section
        level = max(node.level - (1 if part.role == "attachment" else 0), 1)
        identifier = identifiers.get(id(section), "")
        presence = part.presence_of(section)
        outer = [*counts[:level - 1], *[1] * (level - 1 - len(counts))]
        sibling = previous.get(tuple(outer))
        alternative = bool(
            sibling is not None and len(counts) >= level and identifier and sibling[0].identifier == identifier
            and not check.questions.together(sibling[1], presence)  # type: ignore[arg-type]
        )
        last = counts[level - 1] if len(counts) >= level else 0
        counts = [*outer, last if alternative else last + 1]
        parents = [each for each in parents if each.level < node.level]
        text = section.text
        title = text.text[:text.markers.span[0]] if text.markers.marker is not None else text.text
        entry = SectionIndexEntry(
            title=strip_comments(title).strip(),
            identifier=identifier,
            path="/".join([*(each.identifier for each in parents if each.identifier), identifier]),
            level=node.level,
            number=".".join(map(str, counts)),
            alternative=alternative,
            file=part.path,
        )
        parents.append(entry)
        previous[tuple(outer)] = (entry, presence)
        index.sections.append(entry)
        if identifier:
            index.section_lookup.setdefault(identifier, entry)
    by_heading = {}
    ordered = iter(index.sections)
    for _part, node in check.stream():
        if node.kind == "section" and node.section is not None:
            by_heading[id(node.section)] = next(ordered)
    for anchor in check.anchors:
        if anchor.kind in ("item", "paragraph"):
            unit = anchor.unit
            section = unit.parent.section if isinstance(unit, Item) else unit.section if isinstance(unit, Node) else None
            if section is not None:
                index.section_lookup.setdefault(anchor.identifier, by_heading[id(section)])


def _placed(check: Check, part: Part) -> list[PlacedMarker]:
    """The markers of the main file that apply to a paragraph or list item, by their place in the model."""
    if not part.file.positioned and part.file.document.source_map is None:
        return []
    document = part.file.document
    takes = ContentCheck(check, part).takes_anchors
    found: list[PlacedMarker] = []
    groups: list[tuple[int | None, list[Block], list[Node]]] = [(None, document.preamble, part.file.preamble)]
    groups += [
        (number, section.blocks, own.nodes)
        for number, (section, own) in enumerate(zip(document.sections, part.file.sections, strict=True))
    ]
    for number, blocks, nodes in groups:
        for index, (block, node) in enumerate(zip(blocks, nodes, strict=True)):
            if node.kind != "paragraph" and not node.is_list:
                continue
            is_list = block.kind in LIST_KINDS
            lines = [
                (text, inner)
                for inner in node.walk() for text in inner.texts
                if inner.kind == "paragraph" and not inner.quotes and text.markers.marker is not None
                and (not isinstance(inner.parent, Item) or inner.parent.first_paragraph is text)
            ]
            fragments = list_fragments(block) if is_list else block_fragments(block)
            at = 0
            for position, fragment in enumerate(fragments):
                if not fragment.anchor or "{" not in fragment.text:
                    continue
                # (What follows a directive that the model holds apart is only the end of a paragraph's text.)
                held = block.kind in ("definition", "ref", "term")
                markers = read_markers(scan("x" + fragment.text if held else fragment.text))
                if markers.marker is None or at >= len(lines):
                    continue
                text, inner = lines[at]
                at += 1
                start, end = (place - held for place in markers.span)
                include = id(inner) in part.includes
                applies = takes(inner) and not include and markers.marker.well_formed
                unit = inner.parent if isinstance(inner.parent, Item) else inner
                condition = markers.marker.condition if id(unit) in part.conditions else ""
                if not condition and not (applies and markers.marker.identifier):
                    continue
                found.append(PlacedMarker(
                    section=number, block=index, fragment=position, offset=start,
                    source=fragment.text[start:end],
                    identifier=markers.marker.identifier if applies else "",
                    condition=condition,
                    field="suffix" if block.kind in ("ref", "term") else "text",
                    item=fragment.items[-1] if is_list else None,  # type: ignore[union-attr]
                    include_only=include,
                    line=text.line(text.markers.span[0]) if part.file.positioned else None,
                ))
    return found

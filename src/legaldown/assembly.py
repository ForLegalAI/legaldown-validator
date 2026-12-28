"""Assembly (§T7.2): a template and the answers to its questions become a document.

``assemble_file`` applies steps 2 to 7 to one file. It edits the source and
nothing else: each step gives edits, by offsets in the file as read, of the
units, markers and directives that the validator found there, so assembly and
validation cannot read a template differently. ``assemble`` applies it to a
template with its files and linked translations, and checks the result (step 8).
"""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from .directives import Directive
from .files import loader_identity
from .inline import IN_COMMENT
from .markdown import LINE_ENDING_RE, indent_width, is_blank
from .markers import WHEN_RE
from .parser import parse
from .source import Item, Node, Section, SourceFile, Text
from .validator.access import Access
from .validator.combined import conditional_units
from .validator.conditions import VALUE_TYPES, Condition, Presence
from .validator.content import fixed_by
from .validator.core import Analysis, analyse
from .validator.parts import Part, Use
from .validator.result import Diagnostic
from .values import split_value


@dataclass(slots=True)
class AssemblyResult:
    """What assembling a template produced (``Form.assemble``).

    ``output`` is the assembled document; ``files`` its included files and LegalDown
    attachment files that remain, and the linked translations with theirs, by their path from
    the folder of the template, normalized; only one that would read as a URI without it keeps
    its ``./`` (``./a:b.lgd``). A file left without text is ``""``. Both are empty when
    an Error stopped assembly, or when the assembled document has one (``output_failed``).

    ``diagnostics`` are those of the template when it has Errors; otherwise those of the
    answers, and of the assembled document (§T7.2 step 8), with the lines there.
    """

    output: str = ""
    files: dict[str, str] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    #: The template and the answers are in order, and yet the assembled document has an
    #: Error: a defect of legaldown or a gap in the specification (§T7.4). Please report it.
    output_failed: bool = False

    @property
    def ok(self) -> bool:
        return not any(d.level == "error" for d in self.diagnostics)


@dataclass(slots=True)
class Version:
    """One language version of a template: its text as written, and its analysis. *path* is
    its path from the folder of the template, ``""`` for the template itself."""

    text: str
    analysis: Analysis
    path: str = ""


# ── What is asked (§T7.2 step 1) ─────────────────────────────────


@dataclass(slots=True)
class Asked:
    """A place that needs the answer to *question*, and the conditions of the units it lies in."""

    question: str
    presence: Presence
    decision: bool


def enclosing(part: Part, unit: Section | Node | Item) -> Presence:
    """The presence condition of what *unit* lies in (§T3)."""
    outer = unit.section if isinstance(unit, Node) and unit.parent is None else unit.parent
    return part.presence_of(outer)


def places_asking(analysis: Analysis) -> list[Asked]:
    """Every place outside drafting notes that needs an answer, in the order of the document."""
    check = analysis.check
    found: list[tuple[tuple[int, int, int], int, Asked]] = []
    main = check.main
    for entry in analysis.metadata.attachments:
        for condition in entry.presence:
            found.append((check.position(main, entry.line), 0, Asked(condition.question, frozenset(), True)))
    for blank in analysis.metadata.blanks:
        found.append((check.position(main, blank.line), 1, Asked(blank.directive.positional or "", blank.presence, False)))
    for part in check.parts:
        for unit, _line in conditional_units(part):
            start = unit.heading.start if isinstance(unit, Section) else unit.start
            question = part.conditions[id(unit)].question
            found.append((check.position(part, start), 0, Asked(question, enclosing(part, unit), True)))
    for use in check.uses:
        name = use.directive.name
        if name in ("choose", "placeholder") and not use.in_note:
            found.append((check.position(use.part, use.line), 1, Asked(use.value, use.presence, name == "choose")))
    found.sort(key=lambda each: each[:2])
    return [asked for _place, _rank, asked in found]


def reached(places: list[Asked], answers: Mapping[str, str]) -> Iterator[Asked]:
    """The places that lie in text present with these answers; one whose conditions
    have no answer yet is not reached."""
    for asked in places:
        if all(each.question in answers and each.holds(answers[each.question]) for each in asked.presence):
            yield asked


# ── One file ─────────────────────────────────────────────────────

Edit = tuple[int, int, str]


class _Raw:
    """The text of a file as written, with its byte order mark and line endings, by the
    offsets and lines of the file as read (``SourceFile.source``)."""

    def __init__(self, text: str, file: SourceFile) -> None:
        self.text = text
        self.file = file
        self.mark = 1 if text.startswith("\ufeff") else 0
        ends = [match.end() for match in LINE_ENDING_RE.finditer(text)]
        self.starts = [self.mark, *ends]
        first = LINE_ENDING_RE.search(text)
        #: The line ending of an added line (§T7.2).
        self.ending = first.group() if first is not None else "\n"

    def at(self, offset: int) -> int:
        """Where the character at *offset* of the file as read stands in the text."""
        line = self.file.line_at(offset) - 1
        return self.starts[line] + offset - self.file.starts[line]

    def after(self, offset: int) -> int:
        """Where the text up to *offset* of the file as read ends, with the whole line ending when it ends in one."""
        line = self.file.line_at(offset)
        return self.starts[line - 1] if offset == self.file.starts[line - 1] else self.at(offset - 1) + 1

    def line(self, number: int) -> int:
        """Where line *number* begins; the end of the text for the line after the last."""
        return self.starts[number - 1] if number <= len(self.starts) else len(self.text)


def _apply(text: str, start: int, end: int, edits: list[Edit]) -> tuple[str, list[tuple[int, int, int]]]:
    """``text[start:end]`` with *edits*, those inside a larger one left out, and what was
    kept: the offsets of each piece in *text*, and where it is in the result."""
    pieces: list[str] = []
    kept: list[tuple[int, int, int]] = []
    length = 0
    position = start
    for first, last, replacement in sorted(edits, key=lambda edit: (edit[0], -edit[1])):
        if first < position:
            continue
        pieces += [text[position:first], replacement]
        kept.append((position, first, length))
        length += first - position + len(replacement)
        position = last
    pieces.append(text[position:end])
    kept.append((position, end, length))
    return "".join(pieces), kept


def assemble_file(
    analysis: Analysis, part: Part, text: str, answers: Mapping[str, str], *, uses: list[Use] | None = None,
) -> str:
    """Steps 2 to 7 (§T7.2) on the file *part*, whose text as written is *text*. *answers*
    holds the valid answer to each question that has one, the defaults included."""
    raw = _Raw(text, part.file)
    body = raw.line(part.file.body_line)
    front = text[:body]
    if part.role == "main" and part.file.frontmatter is not None:
        front, _kept = _apply(text, 0, body, _frontmatter_edits(analysis, raw, answers))
    uses = [use for use in analysis.check.uses if use.part is part] if uses is None else uses
    edits, removed = _body_edits(analysis, part, raw, answers, uses)
    output, kept = _apply(text, body, len(text), edits)
    output = _collapse(output, _literal_lines(part.file, raw, removed, kept), raw.ending)
    result = front + output
    if not output and front and not front.endswith(("\n", "\r")):
        result += raw.ending
    return result if result.removeprefix("\ufeff").strip(" \t\r\n") else ""


def _literal_lines(
    file: SourceFile, raw: _Raw, removed: list[tuple[int, int]], kept: list[tuple[int, int, int]]
) -> set[int]:
    """Where each line of a code or raw HTML block that remains begins in the output."""
    found = set()
    starts = [start for start, _end, _at in kept]
    gone = [first for first, _last in removed]
    for node in file.nodes():
        if node.kind not in ("code", "html"):
            continue
        run = bisect_right(gone, node.start) - 1
        if run >= 0 and node.start <= removed[run][1]:
            continue
        for number in range(node.start, node.end):
            begin = raw.line(number)
            start, _end, at = kept[bisect_right(starts, begin) - 1]
            found.add(at + begin - start)
    return found


def _collapse(output: str, literal: set[int], ending: str) -> str:
    """Step 7: one empty line for each sequence of blank lines, and one line break at the end."""
    lines: list[str] = []
    after_blank = False
    position = 0
    for line in _lines(output):
        content = line.rstrip("\r\n")
        if position in literal or not is_blank(content):
            lines.append(line)
            after_blank = False
        elif not after_blank:
            lines.append(line[len(content):] or ending)
            after_blank = True
        position += len(line)
    while lines and is_blank(lines[-1].rstrip("\r\n")):
        lines.pop()
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += ending
    return "".join(lines)


def _lines(text: str) -> Iterator[str]:
    position = 0
    for match in LINE_ENDING_RE.finditer(text):
        yield text[position:match.end()]
        position = match.end()
    if position < len(text):
        yield text[position:]


# ── Frontmatter ──────────────────────────────────────────────────


def _entry_end(lines: list[str], index: int, limit: int) -> int:
    """The end of the frontmatter entry whose first line has the *index* (§T7.2): the lines
    after it that are blank, comments, or indented more deeply, without the blank lines
    and comments at its end. YAML lets the items of a list stand in the column of
    their key, so those of a key belong to it too."""
    indent = indent_width(lines[index])
    is_key = re.match(r"-(?:[ \t]|\Z)", lines[index].lstrip(" \t")) is None
    end = index + 1
    for number in range(index + 1, limit):
        line = lines[number]
        if is_blank(line) or line.lstrip(" \t").startswith("#"):
            continue
        width = indent_width(line)
        if width <= indent and not (is_key and width == indent and re.match(r"-(?:[ \t]|\Z)", line.lstrip(" \t"))):
            break
        end = number + 1
    return end


def _frontmatter_edits(analysis: Analysis, raw: _Raw, answers: Mapping[str, str]) -> list[Edit]:
    file, metadata = raw.file, analysis.metadata
    front, root = file.frontmatter, metadata.root
    if front is None or root is None:
        return []
    edits: list[Edit] = []

    def delete(line: int) -> None:
        end = _entry_end(file.lines, line - 1, front.last_line - 1)
        edits.append((raw.line(line), raw.line(end + 1), ""))

    if "questions" in root.entries:
        delete(root.entries["questions"].key.line)
    remaining = 0
    for entry in metadata.attachments:
        if not all(each.holds(answers[each.question]) for each in entry.presence):
            delete(entry.value.line)
            continue
        remaining += 1
        if "when" in entry.value.entries:
            delete(entry.value.entries["when"].key.line)
    if metadata.attachments and not remaining:
        delete(root.entries["attachments"].key.line)
    for blank in metadata.blanks:
        directive = blank.directive
        answer = answers.get(directive.positional or "")
        if answer is None:
            edits += _typed(analysis, directive, raw.after)
            continue
        kind = analysis.check.questions.type(directive.positional or "") or directive.params.get("type", "text")
        written = _measure(answer, kind, directive) if kind in ("money", "duration") else answer
        if blank.value.style == '"':
            written = written.replace("\\", "\\\\").replace('"', '\\"')
        elif blank.value.style == "'":
            written = written.replace("'", "''")
        edits.append((raw.at(directive.start), raw.after(directive.end), written))
    return edits


def _typed(analysis: Analysis, directive: Directive, at: Any) -> list[Edit]:
    """The type of a blank that stays, when only its question's declaration says it (§T7.2 step 5)."""
    kind = analysis.check.questions.type(directive.positional or "")
    if kind not in VALUE_TYPES or "type" in directive.params or directive.positional_span is None:
        return []
    place = at(directive.positional_span[1])
    return [(place, place, f", type={kind}")]


def _measure(answer: str, kind: str, directive: Directive) -> str:
    """An amount or duration with the currency or unit of the answer, or else of the blank."""
    number, unit = split_value(answer)
    if unit is None:
        unit = fixed_by(directive, kind)
    if kind == "duration":
        unit = unit.removesuffix("s") + ("" if number == "1" else "s")
    return f"{number} {unit}"


# ── The body ─────────────────────────────────────────────────────


def _body_edits(
    analysis: Analysis, part: Part, raw: _Raw, answers: Mapping[str, str], uses: list[Use]
) -> tuple[list[Edit], list[tuple[int, int]]]:
    """The edits of steps 2 to 5, and the first and last line of each run removed."""
    file = part.file

    def absent(condition: Condition) -> bool:
        return not condition.holds(answers[condition.question])

    gone = [_trimmed(file, node.start, node.end) for node in file.top_level() if node.note]
    units = conditional_units(part)
    # (a unit whose question has no answer lies in one that is absent: answer-missing says so otherwise)
    known = [(unit, part.conditions[id(unit)]) for unit, _line in units if part.conditions[id(unit)].question in answers]
    gone += [_extent(file, unit) for unit, condition in known if absent(condition)]
    runs = _runs(file, gone)
    edits: list[Edit] = []
    for first, last, indent in runs:
        added = _in_place_of(file, first, last, indent)
        edits.append((raw.line(first), raw.line(last + 1), "".join(line + raw.ending for line in added)))
    marks: list[Edit] = []
    for unit, condition in known:
        if not absent(condition):
            marks += _marker_edits(file, _marked_text(unit))
    marks.sort()
    edits += [(raw.at(start), raw.after(end), text) for start, end, text in marks]
    inserter = _Inserter(file, marks)
    for use in uses:
        directive = use.directive
        if directive.name not in ("choose", "placeholder") or use.in_note:
            continue
        answer = answers.get(use.value)
        if answer is None:
            if directive.name == "placeholder":
                text = use.text
                edits += _typed(analysis, directive, lambda end, text=text: raw.after(text.end_offset(end)))
            continue
        kind = "text" if directive.name == "choose" else (
            analysis.check.questions.type(use.value) or directive.params.get("type", "text")
        )
        if directive.name == "choose":
            written = inserter.insert(use, directive.params[answer])
        elif kind == "text":
            written = inserter.insert(use, answer)
        elif kind == "date":
            written = f"{{{{date: {answer}}}}}"
        else:
            written = f"{{{{{kind}: {_measure(answer, kind, directive)}}}}}"
        start, end = use.text.offset(directive.start), use.text.end_offset(directive.end)
        edits.append((raw.at(start), raw.after(end), written))
    return edits, [(first, last) for first, last, _indent in runs]


def _trimmed(file: SourceFile, start: int, end: int) -> tuple[int, int]:
    """The lines from *start* through the last one before *end* that is not blank."""
    last = min(end, len(file.lines) + 1) - 1
    while last > start and is_blank(file.lines[last - 1]):
        last -= 1
    return start, last


def _extent(file: SourceFile, unit: Section | Node | Item) -> tuple[int, int]:
    if not isinstance(unit, Section):
        return _trimmed(file, unit.start, unit.end)
    end = len(file.lines) + 1
    for section in file.sections[unit.index + 1:]:
        if section.level <= unit.level:
            end = section.heading.start
            break
    return _trimmed(file, unit.heading.start, end)


def _runs(file: SourceFile, gone: list[tuple[int, int]]) -> list[tuple[int, int, int]]:
    """The runs of removed lines: first and last line, and the smallest indentation of
    the first line of what is removed."""
    runs: list[tuple[int, int, int]] = []
    for first, last in sorted(gone, key=lambda each: (each[0], -each[1])):
        indent = indent_width(file.lines[first - 1])
        if runs:
            begin, end, least = runs[-1]
            if last <= end:
                continue
            if all(is_blank(line) for line in file.lines[end:first - 1]):
                runs[-1] = (begin, last, min(least, indent))
                continue
        runs.append((first, last, indent))
    return runs


_CONTINUES_RE = re.compile(r"[ \t]|(?:[-+*]|[0-9]{1,9}[.)])(?:[ \t]|\Z)")


def _in_place_of(file: SourceFile, first: int, last: int, indent: int) -> list[str]:
    """The lines that take the place of a run (§T7.2 step 2)."""
    before, after = first - 1, last + 1
    while before >= file.body_line and is_blank(file.lines[before - 1]):
        before -= 1
    while after <= len(file.lines) and is_blank(file.lines[after - 1]):
        after += 1
    if before < file.body_line or after > len(file.lines):
        return [""]
    lists = _lists_at(file, before)
    items = _lists_at(file, after)
    if any(item.start == after and any(each is found for each, _item in lists) for found, item in items):
        return []
    outside = any(all(each is not other for other, _item in items) for each, _item in lists)
    if outside and _CONTINUES_RE.match(file.lines[after - 1]):
        return ["", " " * indent + "<!-- -->", ""]
    return [""]


def _lists_at(file: SourceFile, line: int) -> list[tuple[Node, Item]]:
    """The lists that *line* belongs to, each with the item, outermost first."""
    found: list[tuple[Node, Item]] = []
    nodes: Any = file.sections
    if file.sections and line >= file.sections[0].heading.start:
        section = file.sections[bisect_right([s.heading.start for s in file.sections], line) - 1]
        nodes = section.nodes
    else:
        nodes = file.preamble
    while True:
        node = next((each for each in nodes if each.start <= line < each.end), None)
        if node is None:
            return found
        nodes = node.nodes
        if node.is_list:
            item = next((each for each in node.items if each.start <= line < each.end), None)
            if item is None:
                return found
            found.append((node, item))
            nodes = item.nodes


def _marked_text(unit: Section | Node | Item) -> Text:
    if isinstance(unit, Section):
        return unit.text
    text = unit.first_paragraph if isinstance(unit, Item) else unit.texts[0]
    assert text is not None  # (it holds the condition)
    return text


def _marker_edits(file: SourceFile, text: Text) -> list[Edit]:
    """Step 3 on the marker that ends *text*, in offsets of the file as read."""
    marker, (start, end) = text.markers.marker, text.markers.span
    if marker is None:
        return []
    if marker.identifier:
        when = WHEN_RE.search(text.text, start, end)
        assert when is not None
        first, last = when.start(), when.start()
        while last < end - 1 and text.text[last] not in " \t\n":
            last += 1
        if text.text[first - 1] in " \t\n":
            while text.text[first - 1] in " \t\n":
                first -= 1
        else:
            while text.text[last] in " \t\n":
                last += 1
        return [(text.offset(first), text.end_offset(last), "")]
    begin, finish = text.offset(start), text.end_offset(end)
    line_start = file.starts[file.line_at(begin) - 1]
    space = begin
    while space > line_start and file.source[space - 1] in " \t":
        space -= 1
    edits: list[Edit] = [(begin if space == line_start else space, finish, "")]
    in_text = text.text.rfind("\n", 0, start) + 1
    if not in_text:
        return edits
    stop = text.text.find("\n", end)
    rest = text.scan.view[in_text:start] + text.scan.view[end:stop if stop >= 0 else None]
    if rest.replace(IN_COMMENT, "").strip(" \t\n"):
        return edits
    line = file.line_at(begin)
    before = file.lines[line - 2]
    if (len(before) - len(before.rstrip("\\"))) % 2:
        edits.append((file.starts[line - 2] + len(before) - 1, file.starts[line - 2] + len(before), ""))
    if not rest.strip(" \t\n"):
        last_line = file.line_at(finish - 1)
        following = file.starts[last_line] if last_line < len(file.lines) else len(file.source)
        edits[0] = (line_start, following, "")
    return edits


# ── Inserting text (§T7.3) ───────────────────────────────────────

_PLAIN = frozenset(" ,.:'’()/%§$€£@#&+-–—")
_BESIDE = frozenset(",.;:(){}")


def _is_letter(char: str) -> bool:
    return unicodedata.category(char)[0] in "LM"


def _is_word(char: str) -> bool:
    return unicodedata.category(char)[0] in "LMN"


@dataclass(slots=True)
class _Openings:
    """Of a paragraph or cell, directives and comments left out: where the first ``[``,
    ``<`` or ``{`` stands, and every ``&``, space and line ending."""

    first: int
    ampersands: list[int]
    spaces: list[int]


class _Inserter:
    """Writes text in the place of a directive, judged in the file as it stands after
    step 3: with *marks*, its edits, made."""

    def __init__(self, file: SourceFile, marks: list[Edit]) -> None:
        self.file = file
        self.marks = {start: end for start, end, _text in marks}
        self._openings: dict[int, _Openings] = {}
        self._letters: dict[int, tuple[int, int]] = {}

    def insert(self, use: Use, value: str) -> str:
        plain = self._empty_fits(use) if not value else self._fits(use, value)
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return value if plain else f'{{{{text: "{escaped}"}}}}'

    def _clear_before(self, use: Use) -> bool:
        """Nothing before it in its paragraph or cell that the text could complete."""
        text = use.text
        found = self._openings.get(id(text))
        if found is None:
            covered = [(each.start, each.end) for each in text.scan.directives]
            covered += [(start, end) for kind, start, end in text.scan.literals if kind == "comment"]
            view = list(text.text)
            for start, end in covered:
                view[start:end] = "\0" * (end - start)
            found = _Openings(
                next((at for at, char in enumerate(view) if char in "[<{"), len(view)),
                [at for at, char in enumerate(view) if char == "&"],
                [at for at, char in enumerate(view) if char in " \n"],
            )
            self._openings[id(text)] = found
        start = use.directive.start
        if found.first < start:
            return False
        ampersand = bisect_left(found.ampersands, start) - 1
        space = bisect_left(found.spaces, start) - 1
        return ampersand < 0 or space >= 0 and found.spaces[space] > found.ampersands[ampersand]

    def _line_before(self, use: Use) -> tuple[bool, bool, str, str]:
        """Of its line before it: whether a letter stands there, whether a ``|`` does, the
        character directly before it, and the nearest that is no space (``""`` for none)."""
        at = use.text.offset(use.directive.start)
        number = self.file.line_at(at)
        begin = self.file.starts[number - 1]
        line = self.file.lines[number - 1]
        if number not in self._letters:
            letter = next((index for index, char in enumerate(line) if _is_letter(char)), len(line))
            bar = line.find("|")
            self._letters[number] = letter, bar if bar >= 0 else len(line)
        letter, bar = self._letters[number]
        column = at - begin
        nearest = column - 1
        while nearest >= 0 and line[nearest] == " ":
            nearest -= 1
        return letter < column, bar < column, line[column - 1:column] if column else "", line[nearest] if nearest >= 0 else ""

    def _line_after(self, use: Use) -> tuple[str, str]:
        """Of its line after it: the character directly there and the nearest that is no space."""
        at = use.text.end_offset(use.directive.end)
        directly = None
        source = self.file.source
        while True:
            if at in self.marks and self.marks[at] > at:
                at = self.marks[at]
                continue
            char = source[at] if at < len(source) and source[at] != "\n" else ""
            if directly is None:
                directly = char
            if char != " ":
                return directly, char
            at += 1

    def _empty_fits(self, use: Use) -> bool:
        letter, _bar, directly_before, before = self._line_before(use)
        directly_after, after = self._line_after(use)
        if not letter or not self._clear_before(use) or not (_is_word(before) or before in _BESIDE):
            return False
        if after:
            return _is_word(after) or after in _BESIDE
        return not directly_after and (_is_word(directly_before) or directly_before in ",.;:)")

    def _fits(self, use: Use, value: str) -> bool:
        if not all(char in _PLAIN or _is_word(char) for char in value) or not any(map(_is_word, value)):
            return False
        letter, bar, before, _nearest = self._line_before(use)
        if not (_is_letter(value[0]) or letter or bar) or before and before in "*_" or not self._clear_before(use):
            return False
        after, _nearest = self._line_after(use)
        if after and after in "*_":
            return False
        if value.endswith(" ") and not (after and _is_word(after)):
            return False
        return value.rfind("&") <= value.rfind(" ") or not after or after in " ,.)"


# ── The template with its files, and the output check ────────────


class _Overlay:
    """Reads the output files, and all others where the template has them (§T7.2 step 8)."""

    def __init__(self, files: dict[str, str], access: Access) -> None:
        self._access = access
        # By file, since a translation in another folder calls the template by another path (``../en/nda.lgd``).
        self._files = {access.identity(path): text for path, text in reversed(files.items())}

    def __call__(self, path: str) -> str | None:
        found = self._files.get(self._access.identity(path))
        return self._access.read(path) if found is None else found

    def find(self, path: str) -> str:
        return "there" if self._access.identity(path) in self._files else self._access.look(path)

    def identify(self, path: str) -> str | None:
        return loader_identity(self._access.load, path) if self._access.load is not None else None


def assemble(versions: list[Version], answers: Mapping[str, str], name: str) -> AssemblyResult:
    """Assemble the *versions* of a template, itself first, with valid *answers*. *name* is
    the name by which its translations know the template."""
    outputs: dict[str, str] = {}
    texts: list[str] = []
    for version in versions:
        check = version.analysis.check
        texts.append(assemble_file(version.analysis, check.main, version.text, answers))
        if version.path:
            outputs[version.path] = texts[-1]
        for part in check.parts[1:]:
            if all(each.holds(answers[each.question]) for each in part.presence if each.question in answers):
                outputs[part.path] = assemble_file(version.analysis, part, check.access.read(part.path) or "", answers)
    diagnostics: list[Diagnostic] = []
    access = versions[0].analysis.check.access
    known = {name: texts[0], **outputs} if name else outputs
    checked = replace(access, load=_Overlay(known, access), _texts={})
    # By file, the name its findings have: translations find the same ones again, by another path (``../en/nda.lgd``).
    names = {access.identity(version.path): version.path for version in versions[1:]}
    if name:
        names.setdefault(access.identity(name), versions[0].analysis.check.main.name)
    for path in outputs:
        names.setdefault(access.identity(path), path)
    for version, text in zip(versions, texts, strict=True):
        original = version.analysis.check.main
        document = parse(text, filename=original.name, on_frontmatter_error="keep")
        for each in analyse(document, access=checked, path_from=version.path).result().diagnostics:
            if each.file:
                each = replace(each, file=names.setdefault(access.identity(each.file), each.file))
            if each not in diagnostics:
                diagnostics.append(each)
    if any(each.level == "error" for each in diagnostics):
        return AssemblyResult(diagnostics=diagnostics, output_failed=True)
    return AssemblyResult(texts[0], outputs, diagnostics)


__all__ = ["AssemblyResult", "Version", "assemble", "places_asking", "reached"]

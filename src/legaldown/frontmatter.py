"""Reading the YAML frontmatter as the specification does (§3.1).

The content of the frontmatter is a map in YAML's failsafe schema with "no
value" added: every value is a text, a list or a map, read as it is written, and
a field with nothing after its colon, or an unquoted ``null`` or ``~``, has no
value. Keys are not repeated, and tags, anchors and aliases are not used. Text
that breaks one of these rules raises ``FrontmatterError`` with the line of the
first place that does.

``read_frontmatter`` gives the values as nodes (``Value``) that say where each is
in the source. The model (``models.Metadata``), the validator and assembly are
all built on them, so they cannot disagree about what the frontmatter says.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import chain, islice
from typing import Any, Literal

import yaml

from .markdown import find_all


class FrontmatterError(yaml.YAMLError, ValueError):
    """The frontmatter cannot be read as §3.1 describes
    (frontmatter-invalid-yaml, §16.6). The message says what is wrong;
    ``line`` is the line of the file, counted from 1, at which it is."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.line = line


@dataclass(slots=True)
class Value:
    """A value of the frontmatter: a ``text``, a ``list``, a ``map``, or ``none``
    (no value, §3.1). *start* and *end* are offsets in the file's text, quotation
    marks included, and *line* is the line of the file it begins on."""

    kind: Literal["text", "none", "list", "map"]
    line: int
    start: int
    end: int
    text: str = ""
    #: ``"`` or ``'`` for a quoted text, ``|`` or ``>`` for a block text, ``""`` for a plain one.
    style: str = ""
    #: A list's or map's own form: written with brackets or braces.
    flow: bool = False
    items: list[Value] = field(default_factory=list)
    entries: dict[str, Entry] = field(default_factory=dict)

    @property
    def quoted(self) -> bool:
        return self.style in ("'", '"')

    @property
    def empty(self) -> bool:
        """True for a value that counts as missing (§16.6): none, whitespace
        only, or an empty list or map."""
        return (
            self.kind == "none"
            or (self.kind == "text" and not self.text.strip())
            or (self.kind == "list" and not self.items)
            or (self.kind == "map" and not self.entries)
        )

    def get(self, key: str) -> Value | None:
        """The value of a map's *key*, or None when the key is not there."""
        entry = self.entries.get(key)
        return None if entry is None else entry.value

    def plain(self) -> Any:
        """The value as Python holds it: ``str``, ``None``, ``list`` or ``dict``."""
        if self.kind == "text":
            return self.text
        if self.kind == "list":
            return [item.plain() for item in self.items]
        if self.kind == "map":
            return {key: entry.value.plain() for key, entry in self.entries.items()}
        return None

    def walk(self, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], Value]]:
        """Every value in this one, itself included, with its path, in the order of the source."""
        stack = [(path, self)]
        while stack:
            at, value = stack.pop()
            yield at, value
            children: list[tuple[tuple[Any, ...], Value]] = [
                ((*at, index), item) for index, item in enumerate(value.items)
            ]
            children += [((*at, key), entry.value) for key, entry in value.entries.items()]
            stack.extend(reversed(children))


@dataclass(slots=True)
class Entry:
    """A key of a map, as a ``Value`` of its own, and its value."""

    key: Value
    value: Value


@dataclass(slots=True)
class Frontmatter:
    """The frontmatter of a file: the *root* map, and the lines and offsets the
    block takes, its ``---`` lines included. With an *error*, the root is an empty
    map: nothing in it can be relied on."""

    root: Value
    #: The line of the closing ``---`` (of the opening one for a block that is not closed).
    last_line: int
    #: Where the body begins.
    end: int
    #: Where the YAML between the ``---`` lines lies.
    content: tuple[int, int]
    error: FrontmatterError | None = None


_FENCE_RE = re.compile(r"---[ \t]*(?:\n|\Z)")
_CLOSING_RE = re.compile(r"^---[ \t]*(?:\n|\Z)", re.MULTILINE)


def begins_with_frontmatter(source: str) -> bool:
    """True if the first line of *source* is ``---`` (§3.1)."""
    return _FENCE_RE.match(source) is not None


def read_frontmatter(source: str) -> Frontmatter | None:
    """The frontmatter of *source*, a file's text with LF line endings and no
    byte order mark, or None when its first line is not ``---``. Frontmatter
    that cannot be read is given with its ``error``. A block that is not
    closed takes the whole file: no part of it can be read as the body."""
    opening = _FENCE_RE.match(source)
    if opening is None:
        return None
    first = opening.end()
    closing = _CLOSING_RE.search(source, first)
    if closing is None:
        root = Value("map", 1, first, len(source))
        error = FrontmatterError("it has no closing '---' line", 1)
        return Frontmatter(root, 1, len(source), (first, len(source)), error)
    last_line = source.count("\n", 0, closing.start()) + 1
    content = (first, closing.start())
    try:
        root = _Reader(source, *content).read()
        error = None
    except FrontmatterError as exc:
        root, error = Value("map", 1, first, closing.start()), exc
    return Frontmatter(root, last_line, closing.end(), content, error)


def read_answers(source: str) -> Value:
    """The map of an answers set (§T7.1), read like the content of frontmatter; a
    first line ``---`` and a last line ``---`` or ``...`` are ignored. *source* has LF
    line endings and no byte order mark. Raises ``FrontmatterError``."""
    opening = _FENCE_RE.match(source)
    start = opening.end() if opening is not None else 0
    ending = _LAST_RE.search(source, start)
    return _Reader(source, start, ending.start() if ending is not None else len(source), 2 if opening else 1).read()


_LAST_RE = re.compile(r"^(?:---|\.\.\.)[ \t]*\n?[ \t\n]*\Z", re.MULTILINE)


#: The most lists and maps in one another that are read: a limit of this implementation, so that no
#: frontmatter runs a tool out of stack.
MAX_DEPTH = 100


class _Loader(yaml.BaseLoader):
    """PyYAML's reading of the source, with the tabs that YAML 1.2 allows between the parts of a line
    and in a plain text. PyYAML refuses them, though not as indentation, where they are none."""

    def _rest_is_blank(self) -> bool:
        length = 0
        while self.peek(length) in " \t":
            length += 1
        return self.peek(length) in "\0\r\n#"

    def scan_to_next_token(self) -> None:
        super().scan_to_next_token()
        while self.peek() == "\t":
            on_its_line = self.buffer[self.pointer - self.column:self.pointer].strip(" \t")
            if not on_its_line and self.column <= self.indent and not self._rest_is_blank():
                return  # it stands for indentation
            while self.peek() in " \t":
                self.forward()
            if not self.flow_level:
                self.allow_simple_key = False  # no key and no ``-`` of a list follows a tab
            super().scan_to_next_token()

    def scan_block_scalar_indicators(self, start_mark: Any) -> tuple[bool | None, int | None]:
        """What stands after the ``|`` or ``>`` of a block text, a tab after it like a space."""
        length = 0
        while self.peek(length) in "+-123456789":
            length += 1
        signs = self.prefix(length)
        keeps, digits = signs.strip("123456789"), signs.strip("+-")
        if len(keeps) > 1 or len(digits) > 1 or self.peek(length) not in "\0 \t\n\r":
            return super().scan_block_scalar_indicators(start_mark)  # (which says what is wrong)
        self.forward(length)
        return (keeps == "+" if keeps else None), (int(digits) if digits else None)

    def scan_block_scalar_ignored_line(self, start_mark: Any) -> None:
        while self.peek() in " \t":
            self.forward()
        super().scan_block_scalar_ignored_line(start_mark)

    def _document_ends(self) -> bool:
        return self.prefix(3) in ("---", "...") and self.peek(3) in "\0 \t\n"

    def scan_plain_spaces(self, indent: int, start_mark: Any) -> list[str] | None:
        """The space inside a plain text, as in PyYAML, a tab like a space."""
        length = 0
        while self.peek(length) in " \t":
            length += 1
        space = self.prefix(length)
        self.forward(length)
        if self.peek() != "\n":
            return [space] if space else []
        self.scan_line_break()
        self.allow_simple_key = True
        breaks = 0
        while not self._document_ends():
            if self.peek() == " " or self.peek() == "\t" and self.column >= indent:
                self.forward()
            elif self.peek() == "\n":
                self.scan_line_break()
                breaks += 1
            else:
                return ["\n"] * breaks or [" "]
        return None


#: Characters that end a line in YAML 1.1, as PyYAML has it, and are text in YAML 1.2.
NO_LINE_ENDS = "\x85\u2028\u2029"


_ESCAPED_RE = re.compile(r"\\(?:u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8}))")


def _stand_ins(text: str) -> dict[int, str]:
    """For each of ``NO_LINE_ENDS`` a character for private use that *text* does not hold, written out or
    as an escape; none when it needs none, or holds all of them."""
    if not any(char in text for char in NO_LINE_ENDS):
        return {}
    used = {ord(char) for char in set(text)} | {int(short or long, 16) for short, long in _ESCAPED_RE.findall(text)}
    free = (chr(code) for code in chain(range(0xE000, 0xF900), range(0xF0000, 0xFFFFE), range(0x100000, 0x10FFFE)) if code not in used)
    return dict(zip(map(ord, NO_LINE_ENDS), islice(free, len(NO_LINE_ENDS)), strict=False))


class _Reader:
    """Builds the values from PyYAML's parser events, which say how each is
    written: the schema of §3.1 is not one of PyYAML's."""

    def __init__(self, source: str, start: int, end: int, first_line: int = 2) -> None:
        self._first_line = first_line
        self._block = source[start:end]
        self._start = start
        self._breaks = find_all(self._block, "\n")
        self._stand_ins = _stand_ins(self._block)
        self._stood_for = {ord(stand_in): chr(char) for char, stand_in in self._stand_ins.items()}

    def _line(self, index: int) -> int:
        return bisect_right(self._breaks, index - 1) + self._first_line

    def _refuse(self, message: str, index: int) -> FrontmatterError:
        return FrontmatterError(message, self._line(min(index, max(len(self._block) - 1, 0))))

    def read(self) -> Value:
        # Every value under construction, outermost first: a list or map, the
        # key waiting for its value, and the mark of its start.
        open_values: list[Value] = []
        waiting: list[Value | None] = []
        root: Value | None = None
        loader = None
        try:
            loader = _Loader(self._block.translate(self._stand_ins))
            while loader.check_event():
                event = loader.get_event()
                if isinstance(event, yaml.DocumentStartEvent) and root is not None:
                    raise self._refuse("it holds more than one YAML document", event.start_mark.index)
                if isinstance(event, yaml.AliasEvent):
                    raise self._refuse(f"an alias (*{event.anchor}) must not be used", event.start_mark.index)
                if isinstance(event, (yaml.ScalarEvent, yaml.CollectionStartEvent)):
                    value = self._value(event)
                    if root is None:
                        root = value
                        if value.kind != "map" and not (value.kind == "none" and value.start == value.end):
                            raise self._refuse("it is not a map of fields", event.start_mark.index)
                    else:
                        self._add(value, open_values[-1], waiting)
                    if isinstance(event, yaml.CollectionStartEvent):
                        if len(open_values) == MAX_DEPTH:
                            raise self._refuse(f"it nests lists and maps more than {MAX_DEPTH} deep", event.start_mark.index)
                        open_values.append(value)
                        waiting.append(None)
                elif isinstance(event, yaml.CollectionEndEvent):
                    closed = open_values.pop()
                    waiting.pop()
                    closed.end = self._start + event.end_mark.index
                    if not closed.flow:
                        self._end_after_last(closed)
        except FrontmatterError:
            raise
        except yaml.MarkedYAMLError as exc:
            mark = exc.problem_mark or exc.context_mark
            what = ", ".join(part for part in (exc.context, exc.problem) if part)
            raise self._refuse(what or "it is not valid YAML", mark.index if mark is not None else 0) from exc
        except yaml.reader.ReaderError as exc:
            what = f"the character U+{ord(self._block[exc.position]):04X} is not allowed in YAML"
            raise self._refuse(what, exc.position) from exc
        except yaml.YAMLError as exc:
            raise self._refuse(str(exc), 0) from exc
        finally:
            if loader is not None:
                loader.dispose()
        if root is None or root.kind == "none":
            return Value("map", self._first_line, self._start, self._start + len(self._block))
        return root

    def _end_after_last(self, value: Value) -> None:
        """End a list or map in block style where its last value ends: PyYAML
        ends it at the next token, past blank lines and comments."""
        last = value.items[-1] if value.items else next(reversed(value.entries.values())).value
        value.end = max(last.end, value.start)

    def _value(self, event: Any) -> Value:
        start, end = event.start_mark.index, event.end_mark.index
        line = self._line(start)
        if event.anchor is not None:
            raise self._refuse(f"an anchor (&{event.anchor}) must not be used", start)
        if event.tag is not None:
            raise self._refuse("a tag (!) must not be used; a text that begins with '!' needs quotation marks", start)
        at = (self._start + start, self._start + end)
        if isinstance(event, yaml.MappingStartEvent):
            return Value("map", line, *at, flow=bool(event.flow_style))
        if isinstance(event, yaml.SequenceStartEvent):
            return Value("list", line, *at, flow=bool(event.flow_style))
        style = event.style or ""
        if not style and event.value in ("", "~", "null"):
            return Value("none", line, *at)
        return Value("text", line, *at, text=event.value.translate(self._stood_for), style=style)

    def _add(self, value: Value, parent: Value, waiting: list[Value | None]) -> None:
        if parent.kind == "list":
            parent.items.append(value)
            return
        key = waiting[-1]
        index = value.start - self._start
        if key is not None:
            parent.entries[key.text] = Entry(key, value)
            waiting[-1] = None
            return
        if value.kind in ("list", "map"):
            raise self._refuse("a key must be a text", index)
        if value.kind == "none":
            value.text = self._block[index:value.end - self._start]  # `null:` is the key "null"
        if value.text in parent.entries:
            raise self._refuse(f"the key '{value.text}' is repeated", index)
        waiting[-1] = value


__all__ = [
    "Entry", "Frontmatter", "FrontmatterError", "Value", "begins_with_frontmatter", "read_answers",
    "read_frontmatter",
]

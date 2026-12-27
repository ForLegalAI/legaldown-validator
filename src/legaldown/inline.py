"""Reading the text of one heading, paragraph or table cell (§11.4).

``scan`` is phase 4 of the processing order: the text is read from left to
right as CommonMark defines, with directives added. Among backslash escapes,
code spans, comments and other raw HTML, autolinks and directives, whichever
starts first wins, and the text it covers is not read again; the address and
title of a link or image are found directly after the ``]`` that closes its
text. ``read_marker`` is phase 5, the anchor or condition marker that ends the
text (§5.2, §5.7, §T3), and ``emphasis`` part of phase 6.

Offsets are into the text as given. ``Inline.view`` has the same length with
everything that is not ordinary text replaced, so that callers looking at
the text around directives (a defined term, a marker) agree with the scan about
what is literal.
"""
from __future__ import annotations

import html
import html.entities
import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass, field
from typing import Literal

from .directives import OPENER_RE, Directive, lex_directive

# What ``view`` holds in place of the text covered by each construct. None of
# them is whitespace, a quotation mark or Markdown punctuation.
IN_DIRECTIVE, IN_COMMENT, IN_LITERAL, ESCAPED = "\x00", "\x01", "\x02", "\x03"

_NEXT_RE = re.compile(r"[\\`<\[\]{]")
_BACKTICKS_RE = re.compile(r"`+")
_PUNCTUATION = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
_AUTOLINK_RE = re.compile(r"<([A-Za-z][A-Za-z0-9.+-]{1,31}:[^\x00-\x20\x7f<>]*)>")
_EMAIL_RE = re.compile(
    r"<([A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*)>"
)
_TAG_RE = re.compile(
    r"<[A-Za-z][A-Za-z0-9-]*"
    r"""(?:[ \t\n]+[A-Za-z_:][A-Za-z0-9_.:-]*(?:[ \t\n]*=[ \t\n]*(?:[^ \t\n"'=<>`]+|'[^']*'|"[^"]*"))?)*+"""
    r"[ \t\n]*/?>|</[A-Za-z][A-Za-z0-9-]*[ \t\n]*>"
)
# The other inline HTML: how it begins, how it ends.
_DECLARATIONS = (("<?", "?>"), ("<![CDATA[", "]]>"), ("<!", ">"))
_REFERENCE_RE = re.compile(r"&(?:#[xX][0-9a-fA-F]{1,6}|#[0-9]{1,7}|[A-Za-z][A-Za-z0-9]*);")
_UNESCAPE_RE = re.compile(r"\\([!-/:-@\[-`{-~])|" + _REFERENCE_RE.pattern)
_SPACE_RE = re.compile(r"[ \t]*(?:\n[ \t]*)?")


@dataclass(slots=True)
class Link:
    """A link, image or autolink. *address* is read as CommonMark does, after
    backslash escapes and character references; *raw* is the address as
    written, without ``<>``. *text* is where its text lies."""

    kind: Literal["link", "image", "autolink", "email"]
    start: int
    end: int
    text: tuple[int, int]
    address: str
    raw: str


@dataclass(slots=True)
class Inline:
    """What ``scan`` found in a text, in order."""

    text: str
    directives: list[Directive] = field(default_factory=list)
    #: The offset of each ``{{`` that begins no directive, once for a run of braces.
    strays: list[int] = field(default_factory=list)
    #: What is not read: ``(kind, start, end)``, *kind* being ``code`` (a code span),
    #: ``comment``, ``html``, ``autolink``, ``target`` (the address and title of a
    #: link or image, brackets included).
    literals: list[tuple[str, int, int]] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    #: The offset of each ``<!--`` that begins a comment which is not closed.
    unclosed_comments: list[int] = field(default_factory=list)
    #: Directive openers in raw HTML, autolinks, addresses and titles, where none is
    #: recognized: ``(the kind of literal, the directive's name, offset)``.
    buried: list[tuple[str, str, int]] = field(default_factory=list)
    view: str = ""



def decode(text: str) -> str:
    """*text* after backslash escapes and character references (CommonMark)."""

    def one(match: re.Match[str]) -> str:
        return match.group(1) or _reference(match.group(0))

    return _UNESCAPE_RE.sub(one, text) if "\\" in text or "&" in text else text


def _reference(source: str) -> str:
    if source.startswith("&#"):
        number = int(source[3:-1], 16) if source[2] in "xX" else int(source[2:-1])
        return chr(number) if 0 < number < 0x110000 and not 0xD800 <= number < 0xE000 else "\ufffd"
    return html.entities.html5.get(source[1:], source)


class _Scanner:
    def __init__(self, text: str) -> None:
        self.text = text
        self.found = Inline(text)
        self._runs: dict[int, list[int]] | None = None
        self._none_after: dict[str, bool] = {}  # closers with no occurrence further on
        self._marker: int | None = None
        self._line_end = 0  # of the line of the last directive

    def _find(self, closer: str, at: int) -> int:
        """``text.find``, which does not search again for a closer that is nowhere further on."""
        if self._none_after.get(closer):
            return -1
        end = self.text.find(closer, at)
        if end < 0:
            self._none_after[closer] = True
        return end

    def _code_end(self, start: int, ticks: int) -> int | None:
        if self._runs is None:
            self._runs = {}
            for run in _BACKTICKS_RE.finditer(self.text):
                self._runs.setdefault(len(run.group()), []).append(run.start())
        starts = self._runs.get(ticks, [])
        at = bisect_left(starts, start + ticks)
        return starts[at] + ticks if at < len(starts) else None

    def _html(self, at: int) -> tuple[str, int] | None:
        """What the ``<`` at *at* begins, and where that ends."""
        text = self.text
        if text.startswith("<!--", at):
            if text.startswith(("<!-->", "<!--->"), at):
                self.found.unclosed_comments.append(at)
                return "html", text.index(">", at) + 1
            end = self._find("-->", at + 4)
            if end >= 0:
                return "comment", end + 3
            self.found.unclosed_comments.append(at)
            return None
        if link := _AUTOLINK_RE.match(text, at) or _EMAIL_RE.match(text, at):
            kind: Literal["autolink", "email"] = "autolink" if link.re is _AUTOLINK_RE else "email"
            self.found.links.append(
                Link(kind, at, link.end(), (at + 1, link.end() - 1), link.group(1), link.group(1))
            )
            return "autolink", link.end()
        if tag := _TAG_RE.match(text, at):
            return "html", tag.end()
        for opening, closing in _DECLARATIONS:
            if text.startswith(opening, at):
                if opening == "<!" and not text[at + 2:at + 3].isascii():
                    return None
                if opening == "<!" and not text[at + 2:at + 3].isalpha():
                    return None
                end = self._find(closing, at + len(opening))
                return ("html", end + len(closing)) if end >= 0 else None
        return None

    def _target(self, at: int) -> tuple[int, int, int] | None:
        """The ``(address "title")`` at *at*: where its address, as written
        without ``<>``, begins and ends, and where the whole ends."""
        text = self.text
        if not text.startswith("(", at):
            return None
        pos = _SPACE_RE.match(text, at + 1).end()  # type: ignore[union-attr]
        if text.startswith("<", pos):
            pointed = re.compile(r"<((?:[^<>\n\\]|\\.)*+)>").match(text, pos)
            if pointed is None:
                return None
            address, pos = pointed.span(1), pointed.end()
        else:
            depth, end = 0, pos
            while end < len(text) and text[end] > " " and text[end] != "\x7f":
                if text[end] == "\\" and text[end + 1:end + 2] in _PUNCTUATION and end + 1 < len(text):
                    end += 1
                elif text[end] == "(":
                    depth += 1
                    if depth > 32:
                        return None
                elif text[end] == ")":
                    if not depth:
                        break
                    depth -= 1
                end += 1
            if depth:
                return None
            address, pos = (pos, end), end
        after = _SPACE_RE.match(text, pos).end()  # type: ignore[union-attr]
        if after > pos and text[after:after + 1] in ('"', "'", "("):
            closer = ")" if text[after] == "(" else text[after]
            if (title_end := self._title_end(after, closer)) is None:
                return None
            after = _SPACE_RE.match(text, title_end).end()  # type: ignore[union-attr]
        return (*address, after + 1) if text.startswith(")", after) else None

    def _title_end(self, at: int, closer: str) -> int | None:
        if self._none_after.get("title" + closer):
            return None
        end = at + 1
        while end < len(self.text):
            if self.text[end] == "\\":
                end += 1
            elif self.text[end] == closer:
                return end + 1
            elif closer == ")" and self.text[end] == "(":
                return None
            end += 1
        self._none_after["title" + closer] = True
        return None

    def _directive(self, at: int) -> Directive:
        """The directive opened at *at*: it extends to the end of its line,
        but not over a marker that ends the text (§11.4)."""
        if self._line_end <= at:
            line_end = self.text.find("\n", at)
            self._line_end = len(self.text) if line_end < 0 else line_end
        limit = self._line_end
        if self._marker is None:
            found = trailing_marker(self.text)
            self._marker = found if found is not None else -1
        if at < self._marker < limit:
            limit = self._marker
        return lex_directive(self.text, at, limit)

    def _bury(self, kind: str, start: int, end: int) -> None:
        for opener in OPENER_RE.finditer(self.text, start, end):
            self.found.buried.append((kind, opener.group(1), opener.start()))

    def run(self) -> Inline:
        text, found = self.text, self.found
        brackets: list[tuple[int, bool]] = []  # the open ``[``: where, and whether of an image
        inactive = 0  # so many of the open ``[``, from the outermost, can open no link: one in it closed
        view: list[str] = []
        kept = 0  # up to where the view is written
        pos = 0

        def cover(start: int, end: int, fill: str) -> None:
            nonlocal kept
            view.append(text[kept:start])
            covered = text[start:end]
            view.append("\n".join(fill * len(line) for line in covered.split("\n")))
            kept = end

        last_stray = -2
        while token := _NEXT_RE.search(text, pos):
            at, sign = token.start(), token.group()
            pos = at + 1
            if sign == "\\":
                if text[pos:pos + 1] in _PUNCTUATION and pos < len(text):
                    cover(at, at + 2, ESCAPED)
                    pos += 1
            elif sign == "`":
                ticks = len(_BACKTICKS_RE.match(text, at).group())  # type: ignore[union-attr]
                end = self._code_end(at, ticks)
                pos = at + ticks
                if end is not None:
                    found.literals.append(("code", at, end))
                    cover(at, end, IN_LITERAL)
                    pos = end
            elif sign == "<":
                if (html_found := self._html(at)) is not None:
                    kind, pos = html_found
                    found.literals.append((kind, at, pos))
                    cover(at, pos, IN_COMMENT if kind == "comment" else IN_LITERAL)
                    if kind != "comment":
                        self._bury(kind, at, pos)
            elif sign == "[":
                image = at > 0 and text[at - 1] == "!" and (at - 1 >= kept)
                brackets.append((at, image))
            elif sign == "]":
                if not brackets:
                    continue
                opening, image = brackets.pop()
                active = image or len(brackets) >= inactive
                inactive = min(inactive, len(brackets))
                if not active or (target := self._target(pos)) is None:
                    continue
                start, stop, end = target
                raw = text[start:stop]
                link = Link("image" if image else "link", opening - image, end, (opening + 1, at), decode(raw), raw)
                found.links.append(link)
                found.literals.append(("target", pos, end))
                cover(pos, end, IN_LITERAL)
                self._bury("target", pos, end)
                pos = end
                if not image:
                    inactive = len(brackets)
            elif text.startswith("{{", at):
                if OPENER_RE.match(text, at) is None:
                    if last_stray != at - 1:
                        found.strays.append(at)
                    last_stray = at
                    continue
                directive = self._directive(at)
                found.directives.append(directive)
                cover(at, directive.end, IN_DIRECTIVE)
                pos = max(directive.end, at + 1)
        view.append(text[kept:])
        found.view = "".join(view)
        found.links.sort(key=lambda link: link.start)
        return found


def scan(text: str) -> Inline:
    """Read *text*, that of one heading, paragraph or table cell (its ``\\|``
    already read as ``|``)."""
    return _Scanner(text).run()


# ---------------------------------------------------------------------------
# Markers (§5.2, §5.7, §T3)
# ---------------------------------------------------------------------------

_TRAILING_RE = re.compile(r"\{(?:#[^{}]*|when=[^{}]*)\}\Z")


def _before_space(text: str, end: int) -> int:
    """The end of ``text[:end]`` without the spaces, tabs and line breaks at its end."""
    while end and text[end - 1] in " \t\n":
        end -= 1
    return end


def trailing_marker(text: str) -> int | None:
    """Where the marker syntax that ends *text* begins, comments after it
    left out, or None: what a directive that is not closed does not run over."""
    if "}" not in text or ("{#" not in text and "{when=" not in text):
        return None
    end = _before_space(text, len(text))
    while text.endswith("-->", 0, end):
        opening = text.rfind("<!--", 0, end - 3)
        if opening < 0 or opening + 4 > end - 3:
            break
        end = _before_space(text, opening)
    begin = text.rfind("{", 0, end)
    if begin < 0 or not text.endswith("}", 0, end) or _TRAILING_RE.match(text[begin:end]) is None:
        return None
    backslashes = begin - len(text[:begin].rstrip("\\"))
    return None if backslashes % 2 else begin


def is_word_space(char: str) -> bool:
    """True for a character with the Unicode ``White_Space`` property (§7.2)."""
    return char in "\t\n\x0b\x0c\r \x85\xa0\u1680\u2028\u2029\u202f\u205f\u3000" or "\u2000" <= char <= "\u200a"


def strip_space(text: str) -> str:
    """*text* without the whitespace (§7.2) at its ends."""
    start, end = 0, len(text)
    while start < end and is_word_space(text[start]):
        start += 1
    while end > start and is_word_space(text[end - 1]):
        end -= 1
    return text[start:end]


# ---------------------------------------------------------------------------
# Emphasis (CommonMark 6.2)
# ---------------------------------------------------------------------------


def _is_punctuation(char: str) -> bool:
    return char in _PUNCTUATION or (not char.isascii() and unicodedata.category(char)[0] in "PS")


def emphasis(found: Inline) -> list[tuple[int, int, int]]:
    """The emphasis in a scanned text: ``(start, end, width)`` of each span, its
    delimiters of *width* 1 (emphasis) or 2 (strong) included. For the rules of
    CommonMark, a covered construct counts as the characters it is written with."""
    text, view = found.text, found.view
    if "*" not in view and "_" not in view:
        return []
    spans: list[tuple[int, int, int]] = []
    runs: list[list[int | str | bool]] = []  # [char, start, length, opens, closes, original length]
    regions = [(link.text[0], link.text[1]) for link in found.links if link.kind in ("link", "image")]
    for match in re.finditer(r"\*+|_+", view):
        start, end = match.span()
        before = text[start - 1] if start else " "
        after = text[end] if end < len(text) else " "
        space_before, space_after = is_word_space(before), is_word_space(after)
        mark_before, mark_after = _is_punctuation(before), _is_punctuation(after)
        left = not space_after and (not mark_after or space_before or mark_before)
        right = not space_before and (not mark_before or space_after or mark_after)
        if match.group()[0] == "*":
            opens, closes = left, right
        else:
            opens, closes = left and (not right or mark_before), right and (not left or mark_after)
        runs.append([match.group()[0], start, end - start, opens, closes, end - start])

    for scope in _by_region(runs, regions):
        stack: list[list[int | str | bool]] = []
        # Below which place in the stack no run of a kind finds its opener (the ``openers_bottom`` of CommonMark).
        bottoms: dict[tuple[int | str | bool, ...], int] = {}
        for run in scope:
            if run[4]:
                kind = (run[0], run[3], int(run[5]) % 3)
                bottom = bottoms.get(kind, 0)
                at = len(stack) - 1
                while at >= bottom and run[2]:
                    opener = stack[at]
                    odd = (opener[4] or run[3]) and (int(opener[5]) + int(run[5])) % 3 == 0 and (
                        int(opener[5]) % 3 or int(run[5]) % 3
                    )
                    if opener[0] != run[0] or odd:
                        at -= 1
                        continue
                    width = 2 if int(opener[2]) >= 2 and int(run[2]) >= 2 else 1
                    begin = int(opener[1]) + int(opener[2]) - width
                    spans.append((begin, int(run[1]) + width, width))
                    opener[2] = int(opener[2]) - width
                    run[1], run[2] = int(run[1]) + width, int(run[2]) - width
                    del stack[at + 1:]
                    if not opener[2]:
                        del stack[at]
                        at -= 1
                    for each, place in bottoms.items():
                        bottoms[each] = min(place, len(stack))
                if run[2]:
                    bottoms[kind] = len(stack)
            if run[2] and run[3]:
                stack.append(run)
    return sorted(spans)


def _by_region(
    runs: list[list[int | str | bool]], regions: list[tuple[int, int]]
) -> list[list[list[int | str | bool]]]:
    """*runs*, in the order of the text, by the innermost link text (*regions*, which nest) that each is
    in: emphasis does not cross its brackets."""
    found: dict[tuple[int, int] | None, list[list[int | str | bool]]] = {}
    inside: list[tuple[int, int]] = []
    coming = sorted(regions, key=lambda each: (-each[0], each[1]))  # the next one last
    for run in runs:
        at = int(run[1])
        while coming and coming[-1][0] <= at:
            region = coming.pop()
            while inside and inside[-1][1] <= region[0]:
                inside.pop()
            inside.append(region)
        while inside and inside[-1][1] <= at:
            inside.pop()
        found.setdefault(inside[-1] if inside else None, []).append(run)
    return list(found.values())


def is_plain(found: Inline) -> bool:
    """True if a scanned text holds no Markdown formatting and no directive:
    only text, backslash escapes, character references and comments (§4.2)."""
    return (
        not found.directives
        and not found.links
        and all(kind == "comment" for kind, _start, _end in found.literals)
        and not emphasis(found)
    )

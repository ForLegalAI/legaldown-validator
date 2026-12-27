"""The checks of one file's body (§16.2, §16.4, §16.5, §T10): its blocks, the text in
them, and its directives as written. What compares identifiers or counts uses
is in ``combined``."""
from __future__ import annotations

import re
import unicodedata
from itertools import pairwise

from ..directives import DIRECTIVE_PARAMS, OPENER_RE, Directive
from ..identifiers import generate_identifier, is_identifier
from ..inline import Link, decode, is_plain
from ..markdown import advance_column, comment_spans, is_drafting_marker, split_link_definitions, strip_comments
from ..source import Item, Node, Section, Text, fence_is_closed, is_blank, is_fenced
from ..values import (
    KNOWN_CURRENCIES,
    OLD_DURATION_UNITS,
    VALID_DURATION_UNITS,
    duration_problem,
    holds_directive,
    is_amount_ambiguous,
    is_currency_code,
    is_valid_iso_date,
    money_problem,
    odd_character,
    refused_character,
    split_value,
)
from .conditions import DECISION_TYPES, parse_condition
from .parts import Check, Definition, Include, Part, Use

PLACEHOLDER_TYPES = ("text", "date", "money", "duration")
MAX_HEADING_DEPTH = 5

_OWN_NUMBER_RE = re.compile(
    r"(?:[0-9]+[.)]|[0-9]+(?:\.[0-9]+)+[.)]?|[IVXLCDM]+[.)]|[A-Z][.)])(?:\s|\Z)"
    r"|(?:(?i:article|section|clause|part|chapter)\s+|§\s*)(?:[0-9]+[a-z]?|[IVXLCDM]+)(?![^\W_])"
)
_BLANK_OPENER_RE = re.compile(r"\{\{(placeholder|choose):")
_UNFINISHED_RE = re.compile(r"\]\(|<[A-Za-z/]")
_LOST_ITEM_RE = re.compile(r"[ \t]*(?:[-+*]|1[.)])[ \t]+\S")
_ALERT_RE = re.compile(r" {0,3}\[![A-Za-z]+\]")
_NOTE_LINE_RE = re.compile(r" {0,3}>")
_LINK_SCHEME_RE = re.compile(r"(?:https?|mailto|tel):", re.IGNORECASE)
#: Parameters of version 0.2 that no longer exist (§16.13).
_OLD_PARAMS = {"money": "currency", "duration": "unit"}


def _hide_comments(text: str) -> str:
    """*text* with its complete comments blanked, line breaks kept."""
    kept, position = [], 0
    for start, end in comment_spans(text):
        if not text.startswith(("<!-->", "<!--->"), start):
            kept += [text[position:start], re.sub("[^\n]", " ", text[start:end])]
            position = end
    return "".join([*kept, text[position:]])


class ContentCheck:
    """Checks the body of *part* and collects what it declares and uses into *check*."""

    def __init__(self, check: Check, part: Part) -> None:
        self.check = check
        self.part = part
        self.file = part.file
        self._columns: dict[int, bool] = {}  # (of `_aligned`, by list)
        self._previous: dict[int, Node] | None = None  # (of `_before`, by node)

    def report(self, rule: str, line: int, message: str, *, level: str = "", host: bool = False) -> None:
        self.check.report(rule, self.part, line, message, level=level, host=host)

    def run(self) -> None:
        self._headings()
        for node in self.file.nodes():
            self._block(node)

    # ── Headings ──────────────────────────────────────────────────

    def _headings(self) -> None:
        part, sections = self.part, self.file.sections
        above = part.above
        level = 0 if above is None else above
        for index, section in enumerate(sections):
            depth, line = section.level, section.heading.start
            if part.role == "main":
                if depth > level + 1:
                    self.report("heading-skip", line, (
                        f"the first heading must be level 1 ('#'), not level {depth}" if index == 0
                        else f"the heading level goes from {level} to {depth}: write '{'#' * (level + 1)}'"
                    ))
            elif index == 0:
                if above is not None and depth != above + 1:
                    where = "an attachment file" if part.role == "attachment" else "a file included here"
                    self.report("fragment-heading-level", line, (
                        f"the first heading of {where} must be '{'#' * (above + 1)}', not '{'#' * depth}'"
                    ))
            elif depth < sections[0].level:
                self.report("fragment-heading-level", line, (
                    f"no heading of the file may have fewer '#' than its first one ('{'#' * sections[0].level}')"
                ))
            elif depth > level + 1:
                self.report("heading-skip", line, (
                    f"the heading level goes from {level} to {depth}: write '{'#' * (level + 1)}'"
                ))
            if depth > MAX_HEADING_DEPTH:
                self.report("heading-depth", line, f"headings go to level {MAX_HEADING_DEPTH}, not {depth}")
            level = depth

    def _heading_text(self, section: Section) -> None:
        text, line = section.text, section.heading.start
        found = text.scan
        if not is_plain(found):
            self.report("heading-not-plain", line, "a heading holds plain text only: no directive and no formatting")
        markers = text.markers
        title = text.text
        if markers.marker is not None:
            title = title[:markers.span[0]]
        if _OWN_NUMBER_RE.match(decode(strip_comments(title)).strip()):
            self.report("heading-hardcoded-number", line, (
                "the heading begins with a number of its own; renderers number the sections"
            ))

    # ── Blocks ────────────────────────────────────────────────────

    def _block(self, node: Node) -> None:
        if node.kind == "section" and node.section is not None:
            self._heading_text(node.section)
        elif node.kind == "code":
            self._code(node)
        elif node.kind == "html":
            self._html(node)
        elif node.kind == "link_definition":
            self.report("link-definition", node.start, (
                "a link reference definition is left out of the document; write links as '[text](address)', "
                "and '\\[' where the line is text"
            ))
        elif node.kind == "rule" and node.underline:
            self.report("heading-underlined", node.start, (
                "the line under the text would make it a heading: put an empty line before a rule, "
                "or write a heading with '#'"
            ))
        elif node.kind == "table":
            width = len(node.rows[0][1])
            for line, cells in node.rows[1:]:
                if len(cells) > width:
                    self.report("table-excess-cells", line, (
                        f"the row has {len(cells)} cells and the header {width}; write a '|' in a cell as '\\|'"
                    ))
        elif node.kind == "quote":
            self._quote(node)
        elif node.is_list and not node.quotes:
            self._list(node)
        for text in node.texts:
            self._text(text)

    def _code(self, node: Node) -> None:
        if not is_fenced(node):
            first = next((n for n, line in enumerate(node.raw.split("\n")) if not is_blank(line)), 0)
            self.report("code-indented", node.start + first, (
                "text indented by four or more columns is code; begin it further to the left"
            ))
        elif not fence_is_closed(node):
            self.report("code-unclosed", node.start, "the code block has no closing line")

    def _html(self, node: Node) -> None:
        shown = _hide_comments(node.raw)
        if node.raw.lstrip(" \t").startswith("<!--"):
            if shown.strip():
                problem = "is not closed" if shown.lstrip().startswith("<!--") else "is followed by text on its line"
                self.report("comment-malformed", node.start, (
                    f"a comment {problem}, so that what follows is not read; write comments on lines of their own"
                ))
        elif shown.strip():
            self.report("raw-html", node.start, "raw HTML has no meaning and is printed as written; write '\\<' for '<'")
        for match in _BLANK_OPENER_RE.finditer(shown):
            self.report("insertion-boundary", node.start + shown.count("\n", 0, match.start()), (
                f"'{{{{{match.group(1)}:}}}}' stands in raw HTML, where it cannot be filled"
            ))

    def _quote(self, node: Node) -> None:
        first = node.raw.split("\n", 1)[0]
        if is_drafting_marker(first):
            if not node.top_level:
                self.report("drafting-note-invalid", node.start, (
                    "a drafting note stands at the top level of its file, not in a list item or quote"
                ))
                return
            for line in range(node.start, node.end):
                if not _NOTE_LINE_RE.match(self.file.lines[line - 1]):
                    self.report("drafting-note-invalid", line, (
                        "the line belongs to the drafting note above, but does not begin with '>'; "
                        "leave an empty line after a note"
                    ))
                    break
            if self.part.role == "include" and self.check.is_template:
                self.report("template-fragment-invalid", node.start, (
                    "an included file of a template holds no drafting note"
                ))
        elif _ALERT_RE.match(first):
            self.report("drafting-note-unrecognized", node.start, (
                f"'{first.strip()}' is not '[!DRAFTING]': the quote is part of the document, not a drafting note"
            ))

    # ── Lists (§8.2) ──────────────────────────────────────────────

    def _list(self, node: Node) -> None:
        problem = self._accident(node)
        if problem is not None:
            line, message = problem
            self.report("list-suspicious", line, f"{message}; if no list is meant, write a '\\' before the '.', ')' or '-'")

    def _accident(self, node: Node) -> tuple[int, str] | None:
        """Why the list *node* looks accidental, and where."""
        nested = isinstance(node.parent, Item)
        if not nested:
            before = self._before(node)
            if before is not None and before.kind == "paragraph" and before.end == node.start:
                return node.start, "a list follows a line of text without an empty line between them"
        for item in node.items:
            for inner in item.nodes:
                if inner.kind != "paragraph":
                    continue
                for line in range(inner.start + 1, inner.end):
                    written = self.file.lines[line - 1]
                    indent = advance_column(0, written[:len(written) - len(written.lstrip(" \t"))])
                    if indent < item.content_column:
                        return line, "the line is indented less than the list item above, but belongs to it"
        if not nested and len(node.items) == 1:
            return node.start, "the list has only one item"
        numbers = [int(item.number) for item in node.items if item.number is not None]
        if numbers and numbers != list(range(1, len(numbers) + 1)) and set(numbers) != {1}:
            return node.start, "the items are numbered neither 1, 2, 3 nor all 1, and their numbers are replaced"
        for item in node.items:
            if item.nodes and item.nodes[0].is_list:
                return item.start, "the item begins with another list"
            if any(inner.kind == "heading" for inner in item.nodes):
                return item.start, "the item contains a heading, which opens no section there"
        return None

    def _before(self, node: Node) -> Node | None:
        """The block before *node*, which is at the top level of the file."""
        if self._previous is None:
            self._previous = {
                id(after): before
                for nodes in (self.file.preamble, *(section.nodes for section in self.file.sections))
                for before, after in pairwise(nodes)
            }
        return self._previous.get(id(node))

    def _lost_list(self, text: Text) -> None:
        node = text.node
        for line in range(node.start + 1, node.end):
            if _LOST_ITEM_RE.match(self.file.lines[line - 1]):
                self.report("list-suspicious", line, (
                    "the line looks like a list item, but continues the paragraph above; "
                    "leave an empty line before the list and indent it less"
                ))
                return

    # ── Text ──────────────────────────────────────────────────────

    def _text(self, text: Text) -> None:
        node, found = text.node, text.scan
        heading = node.kind == "section"
        for at in found.unclosed_comments:
            self.report("comment-malformed", text.line(at), "a comment is not closed; write a literal '<!--' as '\\<!--'")
        for at in found.strays:
            self.report("brace-stray", text.line(at), "'{{' begins no directive here; write a literal one as '\\{{'")
        self._markers(text)
        if heading:
            return
        if node.kind == "paragraph" and not node.quotes:
            self._lost_list(text)
        tags = {text.line(start) for kind, start, _end in found.literals if kind == "html"}
        for line in sorted(tags):
            self.report("raw-html", line, "raw HTML has no meaning and is printed as written; write '\\<' for '<'")
        for kind, name, at in found.buried:
            where = "raw HTML" if kind == "html" else "a link's or image's address or title"
            if name in ("placeholder", "choose"):
                self.report("insertion-boundary", text.line(at), f"'{{{{{name}:}}}}' stands in {where}, where it cannot be filled")
            elif kind != "html":
                self.report("brace-stray", text.line(at), f"'{{{{{name}:}}}}' stands in {where}, where it is no directive")
        for link in found.links:
            self._link(text, link)
        in_note = node.in_note
        presence = self.part.presence_of(node)
        include = self._include(text)
        uses = []
        for directive in found.directives:
            if directive.malformed:
                self.report("directive-malformed", text.line(directive.start), (
                    f"'{{{{{directive.name}:}}}}' is malformed: {directive.malformed}"
                ))
                continue
            use = Use(directive, self.part, text, text.line(directive.start), presence, in_note)
            uses.append(use)
            self._directive(use, include)
        self.check.uses += uses
        self._unfinished(text, uses)
        if node.kind == "paragraph":
            self._empty_paragraph(text, uses)
        self._definitions(text, in_note)

    def _link(self, text: Text, link: Link) -> None:
        line = text.line(link.start)
        if link.kind == "image":
            self._image(link, line)
        elif link.kind != "email" and not _LINK_SCHEME_RE.match(link.address):
            self.report("link-address-invalid", line, (
                f"the address '{link.address}' does not begin with 'https:', 'http:', 'mailto:' or 'tel:', "
                "so only the text is printed"
            ))

    def _image(self, link: Link, line: int) -> None:
        access = self.check.access
        if not link.address:
            self.report("image-file-missing", line, "the image names no file")
            return
        name = access.join(self.part.path, link.address)
        if problem := access.problem(name, link.address, source=link.raw):
            self.report(problem, line, path_message(problem, link.address))
            return
        found = access.look(name)
        if found == "missing":
            self.report("image-file-missing", line, f"the image file '{link.address}' does not exist")
        elif found == "outside":
            self.report("path-outside-root", line, path_message("path-outside-root", link.address))
        elif found == "unread":
            self.check.skip(name, "existence", self.part, line)

    def _unfinished(self, text: Text, uses: list[Use]) -> None:
        """A blank after the beginning of a link or tag, which an answer could complete (§10.7)."""
        blanks = [use for use in uses if use.directive.name in ("placeholder", "choose")]
        if not blanks:
            return
        opening = _UNFINISHED_RE.search(text.scan.view)
        for use in blanks if opening is not None else ():
            if opening.start() < use.directive.start:  # type: ignore[union-attr]
                self.report("insertion-boundary", use.line, (
                    f"'{opening.group()}' stands before the blank, and an answer could complete "  # type: ignore[union-attr]
                    "a link or tag with it; write a '\\' before it"
                ))

    def _empty_paragraph(self, text: Text, uses: list[Use]) -> None:
        """A paragraph of choices alone that can all be empty (§T5)."""
        if not uses or any(
            use.directive.name != "choose" or all(phrase.strip(" ") for phrase in use.directive.params.values())
            for use in uses
        ):
            return
        rest = list(text.scan.view)
        if text.markers.marker is not None:
            start, end = text.markers.span
            rest[start:end] = " " * (end - start)
        left = re.sub(r"[\x00\x01]", " ", "".join(rest))
        if len(uses) == len(text.scan.directives) and not re.sub(r"\\(?=[ \t]*(?:\n|\Z))", "", left).strip(" \t\n\x03"):
            self.report("insertion-boundary", uses[0].line, (
                "the paragraph would be empty for some answers; make it conditional with '{when=...}' instead"
            ))

    # ── Markers (§5.7, §T3) ───────────────────────────────────────

    def takes_anchors(self, node: Node) -> bool:
        """Whether items and paragraphs at the place of *node* may carry anchors (§4.4, §5.7)."""
        return node.section is not None or self.part.role != "main" and not self.part.in_preamble

    def _markers(self, text: Text) -> None:
        markers = text.markers
        for start, _end, holds_when in markers.literal:
            self._literal_marker(text, start, holds_when)
        marker = markers.marker
        if marker is None:
            return
        node, start = text.node, markers.span[0]
        line = text.line(start)
        unit: Section | Item | Node | None = None
        if node.kind == "section":
            unit = node.section
        elif node.kind == "paragraph" and not node.quotes:
            if isinstance(node.parent, Item):
                unit = node.parent if node.parent.first_paragraph is text else None
            else:
                unit = node
        include = isinstance(unit, Node) and self._is_include_paragraph(text)
        if unit is None or marker.identifier and not isinstance(unit, Section) and (
            include or not self.takes_anchors(node)
        ):
            if not (include and not marker.condition):  # include-not-alone says it
                self._literal_marker(text, start, bool(marker.condition), include=include)
            return
        if not marker.well_formed:
            self.report("anchor-format", line, format_message(marker.identifier))
        if marker.condition:
            self._condition(text, unit, marker.condition, line)

    def _literal_marker(self, text: Text, start: int, holds_when: bool, *, include: bool = False) -> None:
        if holds_when:
            self.report("condition-invalid", text.line(start), (
                "the condition does not take effect here: write one marker '{#id when=...}' at the end of a "
                "heading, a paragraph, or a list item's first paragraph"
                + ("; after an '{{include:}}', write '{when=...}' alone" if include else "")
            ))
        elif not self._is_include_paragraph(text):
            self.report("anchor-misplaced", text.line(start), (
                "the marker is no anchor here and is printed as written: an anchor ends a heading, a paragraph, "
                "or a list item's first paragraph, after the first heading"
            ))

    def _condition(self, text: Text, unit: Section | Item | Node, written: str, line: int) -> None:
        problem = ""
        if isinstance(unit, Item):
            siblings = unit.parent
            outer = siblings.parent
            if unit is siblings.items[0] and isinstance(outer, Item) and outer.nodes[0] is siblings:
                problem = "it belongs to the first item of a list that begins an item of another list"
            elif not self._aligned(siblings):
                problem = "the items of the list do not all begin in the same column"
        if not problem and not isinstance(unit, Section):
            problem = self._unsafe_without(text)
        condition = parse_condition(written)
        host = False
        if not problem and self.check.questions_known:
            problem = self.check.questions.condition_problem(condition)
            host = condition is not None and condition.question not in self.check.questions.entries
        if self.part.role == "include" and self.check.is_template:
            self.report("template-fragment-invalid", line, (
                "an included file of a template holds no condition; put it on the '{{include:}}' paragraph"
            ))
        if problem:
            self.report("condition-invalid", line, f"the condition '{written}' is not valid: {problem}", host=host)
        elif condition is not None:
            self.part.conditions[id(unit)] = condition

    def _aligned(self, items: Node) -> bool:
        """True if the items of a list all begin in the same column."""
        found = self._columns.get(id(items))
        if found is None:
            found = self._columns[id(items)] = len({item.column for item in items.items}) <= 1
        return found

    def _unsafe_without(self, text: Text) -> str:
        """Why the paragraph would be something else once its marker is gone (§T3)."""
        marker, (start, end) = text.markers.marker, text.markers.span
        assert marker is not None
        kept = f"{{#{marker.identifier}}}" if marker.identifier else ""
        without = text.text[:start] + kept + text.text[end:]
        if split_link_definitions(without.split("\n"))[0]:
            return "without it, the text would be a link reference definition; write '\\['"
        if not marker.identifier:
            before = text.text[text.text.rfind("\n", 0, start) + 1:start]
            if before.strip(" \t") and not any(char.isalpha() or _is_mark(char) for char in before):
                return "no letter stands before it on its line, which could mean something else without it"
        return ""

    # ── Includes (§12.1) ──────────────────────────────────────────

    def _is_include_paragraph(self, text: Text) -> bool:
        return self.part.role == "main" and text.node.top_level and any(
            directive.name == "include" and not directive.malformed for directive in text.scan.directives
        )

    def _include(self, text: Text) -> Include | None:
        """The include that *text* consists of, apart from a condition and comments."""
        return self.part.includes.get(id(text.node))

    # ── Definitions (§7.2) ────────────────────────────────────────

    def _definitions(self, text: Text, in_note: bool) -> None:
        for anchor in text.definitions:
            line = text.line(anchor.directive.start)
            written = anchor.directive.positional
            if in_note:
                # (It is not registered: assembly removes it, so nothing can refer to it or repeat it.)
                self.report("drafting-note-def", line, "a definition in a drafting note is removed with the note")
                continue
            if written is not None and not is_identifier(written):
                self.report("anchor-format", line, format_message(written))
            if anchor.term is None:
                self.report("def-no-quoted-span", line, f"'{{{{def:}}}}' defines no term: {anchor.problem}")
                continue
            if anchor.variable:
                self.report("def-term-variable", line, "a defined term holds no blank or choice")
            if anchor.emphasis:
                self.report("def-emphasis", line, "a defined term is written without emphasis; the style template sets it")
            identifier = anchor.identifier
            if not identifier or not is_identifier(identifier):
                continue
            if written is None and generate_identifier(anchor.term)[1]:
                self.report("def-lossy-slug", line, (
                    f"the automatic identifier '{identifier}' of \"{anchor.term}\" lost letters; write one"
                ))
            self.check.definitions.append(Definition(
                identifier, anchor.term, written is None, self.part, line, self.part.presence_of(text.node)
            ))

    # ── Directives ────────────────────────────────────────────────

    def _directive(self, use: Use, include: Include | None) -> None:
        directive, name, line = use.directive, use.directive.name, use.line
        for param, value in directive.curly_quoted():
            self.report("value-curly-quote", line, (
                f"the value {param or 'of the directive'} begins with '{value[0]}'; values are quoted with '\"'"
            ))
        if name not in DIRECTIVE_PARAMS:
            hint = {
                "side": "; use a defined term with '{{term:}}'", "field": "; use '{{text:}}'",
            }.get(name, "")
            self.report(
                "directive-unknown", line, f"there is no directive '{{{{{name}:}}}}'{hint}",
                level="warning" if self.check.newer_version else "",
            )
            return
        old = _OLD_PARAMS.get(name, "")
        kind = self.effective_type(directive) if name == "placeholder" else None
        for param in directive.unknown_params(effective_type=kind):
            if param != old:
                self.report("directive-unknown-param", line, f"'{{{{{name}:}}}}' has no parameter '{param}' here; it is ignored")
        if "label" in DIRECTIVE_PARAMS[name] and "label" in directive.params:
            label = directive.params["label"]
            if not label.strip() or holds_directive(label):
                self.report("label-invalid", line, "a label is empty" if not label.strip() else "a label holds a directive")
        if old and old in directive.params:
            example = "{{money: 500 EUR}}" if name == "money" else "{{duration: 30 days}}"
            self.report("old-syntax", line, f"'{old}=' is a form of an earlier version; write '{example}'")
            return
        value = directive.positional
        odd = odd_character(value or "")
        hint = f" (it holds {odd})" if odd else ""
        if name == "date" and not is_valid_iso_date(value or ""):
            self.report("date-invalid", line, f"'{value or ''}' is no date in the form YYYY-MM-DD{hint}")
        elif name == "money":
            self._money(value or "", line, hint)
        elif name == "duration" and (problem := duration_problem(value or "")):
            self.report(problem, line, (
                f"'{value or ''}' is no duration: write a number and a unit, such as '30 days'{hint}"
            ))
        elif name == "text" and (value is None or holds_directive(value)):
            self.report("text-invalid", line, "'{{text:}}' has no value" if value is None else "the text holds a directive")
        elif name == "placeholder":
            self._placeholder(directive, line, kind)
        elif name == "choose":
            self._choose(directive, line)
        elif name == "include" and self.part.role != "main":
            self.report("include-nested", line, "an included file or attachment file holds no '{{include:}}'")
        elif name == "include" and include is None:
            self.report("include-not-alone", line, (
                "'{{include:}}' stands alone in a paragraph of its own, at the top level of the main file"
            ))

    def _money(self, value: str, line: int, hint: str) -> None:
        problem = money_problem(value)
        if problem == "money-missing-currency":
            self.report(problem, line, f"'{value}' has no currency: write '{value} EUR'")
        elif problem:
            self.report(problem, line, f"'{value}' is no amount: write a number and a currency, such as '10000.50 EUR'{hint}")
        else:
            number, currency = split_value(value)
            self.amount(number, currency or "", line)

    def amount(self, number: str, currency: str, line: int) -> None:
        """The Warnings about a well-formed amount (§10.3)."""
        if currency not in KNOWN_CURRENCIES:
            self.report("money-unknown-currency", line, f"'{currency}' is not a current ISO 4217 code")
        elif is_amount_ambiguous(number, currency):
            whole, _point, thousands = number.partition(".")
            self.report("money-amount-ambiguous", line, (
                f"'{number}' may mean {whole}{thousands} or {number.rstrip('0').rstrip('.')}: "
                f"write '{whole}{thousands} {currency}' or '{whole}.{thousands[:2]} {currency}'"
            ))

    def effective_type(self, directive: Directive) -> str:
        """The type of a placeholder: that of its declared question, else its own, else text (§T2)."""
        declared = self.check.questions.type(directive.positional or "")
        if declared in PLACEHOLDER_TYPES:
            return declared or "text"
        return directive.params.get("type", "text")

    def _placeholder(self, directive: Directive, line: int, kind: str | None) -> None:
        for rule, message, level in placeholder_problems(directive, kind or "text"):
            self.report(rule, line, message, level=level)

    def _choose(self, directive: Directive, line: int) -> None:
        questions = self.check.questions
        question, params = directive.positional or "", directive.params
        for answer, phrase in params.items():
            if char := refused_character(phrase):
                self.report("choose-invalid", line, f"the phrase for '{answer}' holds {char}, which it must not")
        if not self.check.questions_known or questions.broken(question):
            return
        if questions.type(question) not in DECISION_TYPES:
            self.report("choose-invalid", line, (
                f"'{question}' is not a declared boolean or choice question"
            ), host=bool(question) and question not in questions.entries)
            return
        answers = questions.answers(question)
        missing = [answer for answer in answers if answer not in params]
        extra = [param for param in params if param not in answers]
        if missing or extra:
            self.report("choose-invalid", line, f"'{question}' has the answers {', '.join(answers)}" + (
                f"; no phrase is given for {', '.join(missing)}" if missing else ""
            ) + (f"; {', '.join(extra)} is none of them" if extra else ""))


def placeholder_problems(directive: Directive, kind: str) -> list[tuple[str, str, str]]:
    """What is wrong with a well-formed ``{{placeholder:}}`` of the effective type *kind*
    as written (§10.7): ``(rule, message, level)``."""
    found = []
    identifier = directive.positional or ""
    if not is_identifier(identifier):
        found.append(("placeholder-id-malformed", f"'{identifier}' is no placeholder id: {_FORMAT}", ""))
    written = directive.params.get("type")
    if written is not None and written not in PLACEHOLDER_TYPES:
        found.append(("placeholder-type-invalid", f"'{written}' is no placeholder type: write text, date, money or duration", ""))
    currency = directive.params.get("currency")
    if kind == "money" and currency is not None and currency not in KNOWN_CURRENCIES:
        level = "warning" if is_currency_code(currency) else "error"
        found.append(("placeholder-unknown-currency", f"'{currency}' is not a current ISO 4217 code", level))
    unit = directive.params.get("unit")
    if kind == "duration" and unit is not None and unit not in VALID_DURATION_UNITS:
        if unit in OLD_DURATION_UNITS:
            found.append(("old-syntax", f"'unit={unit}' is a form of an earlier version; write 'unit={OLD_DURATION_UNITS[unit]}'", ""))
        else:
            found.append(("duration-invalid-unit", f"'{unit}' is no unit: write days, weeks, months, years, hours, minutes or seconds", ""))
    return found


def fixed_by(directive: Directive, kind: str) -> str:
    """The currency or the unit (in the singular) a placeholder of type *kind* fixes, or ``""``."""
    if kind == "money":
        return directive.params.get("currency", "")
    unit = directive.params.get("unit", "")
    return unit.removesuffix("s") if kind == "duration" and unit in VALID_DURATION_UNITS else ""


_FORMAT = "an identifier holds lowercase letters a-z, digits and hyphens, and begins with a letter"


def format_message(identifier: str) -> str:
    return f"'{identifier}' is no identifier: {_FORMAT[len('an identifier '):]}".replace(": holds", ": one holds")


def _is_mark(char: str) -> bool:
    return unicodedata.category(char).startswith("M")


def path_message(rule: str, path: str) -> str:
    if rule == "path-not-relative":
        return f"'{path}' is not a relative path with '/' between folders"
    return f"'{path}' leads out of the document root"


def holds_condition(part: Part) -> bool:
    """True if a file holds a condition or a ``{{choose:}}``, which makes the document a template (§15)."""
    for node in part.file.nodes():
        for text in node.texts:
            marker = text.markers.marker if "when=" in text.text else None
            if marker is not None and marker.condition:
                return True
            if "{{choose:" in text.text and any(
                each.name == "choose" and not each.malformed for each in text.scan.directives
            ):
                return True
    return False


__all__ = ["ContentCheck", "OPENER_RE", "fixed_by", "holds_condition", "path_message", "placeholder_problems"]

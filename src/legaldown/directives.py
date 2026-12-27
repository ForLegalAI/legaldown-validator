"""LegalDown directive syntax (spec section 11).

A directive is recognized in two steps: its generic shape
``{{name: argument, argument, ...}}`` is lexed by the §11.2 grammar, and only
then are its named parameters compared with the ones the directive defines.
Because the shape is recognized independently of the vocabulary, a parameter
the directive does not define, parameters in an unconventional order, or a
quoted value (§11.3) never hide the directive from the checks that apply to
it.

This module is the single source of truth for directive syntax; ``inline``
reads the text around directives (§11.4). It is reused by the parser,
serializer, validator, and assembly.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

# Named parameters each directive defines (§6, §7, §10, §12, §T5). Placeholder
# ``currency`` and ``unit`` are type-specific: they are defined only when the
# effective type is ``money`` or ``duration`` (§10.7).
DIRECTIVE_PARAMS: dict[str, frozenset[str]] = {
    "ref": frozenset(),
    "def": frozenset(),
    "term": frozenset({"label"}),
    "date": frozenset(),
    "money": frozenset(),
    "party": frozenset({"label"}),
    "duration": frozenset(),
    "text": frozenset(),
    "placeholder": frozenset({"type", "currency", "unit"}),
    "include": frozenset(),
    "attach": frozenset({"label"}),
    # Its parameters are the answers of the question it names (§T5), so
    # the document, not this vocabulary, defines them.
    "choose": frozenset(),
}

# Directives whose named parameters the document defines: they are checked
# against it (choose-invalid), never reported as unknown parameters.
_DOCUMENT_DEFINED_PARAMS: frozenset[str] = frozenset({"choose"})

# Parameters defined only for one value of the directive's ``type`` (§10.7):
# a placeholder takes ``currency`` only when its effective type is ``money``,
# and ``unit`` only when it is ``duration``.
PLACEHOLDER_TYPE_PARAMS: dict[str, str] = {"money": "currency", "duration": "unit"}
_TYPE_SPECIFIC_PARAMS: dict[tuple[str, str], str] = {
    ("placeholder", param): placeholder_type
    for placeholder_type, param in PLACEHOLDER_TYPE_PARAMS.items()
}

# Typographic double quotation marks (§11.3). Only the straight ``"`` quotes
# a value, so an unquoted value that begins with one of these usually means
# an editor curled an intended ``"`` (value-curly-quote).
CURLY_DOUBLE_QUOTES = "“”„«»"

# Directive vocabulary defined by §11.1.
KNOWN_DIRECTIVES: frozenset[str] = frozenset(DIRECTIVE_PARAMS)

# §11.4 opener commitment: ``{{`` immediately followed by a name and ``:``.
OPENER_RE = re.compile(r"\{\{([a-z]+):")
_PARAM_NAME_RE = re.compile(r"[a-z][a-z0-9-]*=")
_WS = " \t"


@dataclass(slots=True)
class Directive:
    """One directive occurrence in a piece of text.

    Values are decoded: quoting and escapes are removed and unquoted values
    trimmed (§11.3). ``positional`` is ``None`` when there is no positional
    value. ``unquoted`` lists each argument written without
    quotes, as ``(parameter, value)`` with ``""`` for the positional value,
    in source order. ``malformed`` describes the violation (§11.4), or
    is empty for a well-formed directive; a malformed directive carries no
    arguments. One that is complete ends at its ``}}``; any other extends to the
    end of its line, but not over a marker that ends the text.

    ``positional_span`` and ``param_spans`` say where the values are: the
    offsets ``(start, end)`` in the lexed text of each value as written, quotes
    included, so ``text[start:end]`` is what to replace to change the value. A
    malformed directive has none.
    """

    name: str
    positional: str | None
    params: dict[str, str]
    malformed: str
    start: int
    end: int
    source: str
    unquoted: tuple[tuple[str, str], ...] = ()
    positional_span: tuple[int, int] | None = None
    param_spans: dict[str, tuple[int, int]] = field(default_factory=dict)

    def curly_quoted(self) -> list[tuple[str, str]]:
        """The ``unquoted`` arguments whose value begins with a typographic
        double quotation mark: probably an intended ``"`` (§11.3)."""
        return [(param, value) for param, value in self.unquoted if value[0] in CURLY_DOUBLE_QUOTES]

    def unknown_params(self, *, effective_type: str | None = None) -> list[str]:
        """Named parameters this directive does not define, in source order.

        A type-specific parameter is defined only for its type: the
        *effective_type* when the caller knows it (a placeholder's type can
        come from its declared question, §T2), else the ``type`` written in
        the directive, defaulting to ``text``. Empty for a directive name
        outside the vocabulary, which is reported as an unknown directive
        instead, and for ``{{choose:}}``, whose parameters are the answers
        to its question (§T5).
        """
        if self.name not in DIRECTIVE_PARAMS or self.name in _DOCUMENT_DEFINED_PARAMS:
            return []
        directive_type = effective_type or self.params.get("type", "text")
        return [param for param in self.params if not self._defines(param, directive_type)]

    def _defines(self, param: str, directive_type: str) -> bool:
        if param not in DIRECTIVE_PARAMS[self.name]:
            return False
        required_type = _TYPE_SPECIFIC_PARAMS.get((self.name, param))
        return required_type is None or directive_type == required_type


class _Malformed(Exception):
    """A directive that is malformed; *end* is where a complete one ends."""

    def __init__(self, reason: str, end: int | None = None) -> None:
        super().__init__(reason)
        self.end = end


_UNCLOSED = "not closed with '}}' on the same line"


def _skip_ws(text: str, pos: int, limit: int) -> int:
    while pos < limit and text[pos] in _WS:
        pos += 1
    return pos


_QUOTED_RE = re.compile(r'"((?:[^"\\\n]|\\.)*+)"')
_UNQUOTED_RE = re.compile(r"(?:[^,\n}]|\}(?!\}))*+")


def _lex_value(text: str, pos: int, limit: int) -> tuple[str, tuple[int, int], int, bool]:
    """Lex one value at *pos*: decoded, where it is written (quotes included),
    the offset of the ``,`` or ``}}`` that ends it, and whether it is quoted."""
    pos = _skip_ws(text, pos, limit)
    if text.startswith('"', pos, limit):
        quoted = _QUOTED_RE.match(text, pos, limit)
        if quoted is None:
            raise _Malformed("unterminated quoted value")
        end = _skip_ws(text, quoted.end(), limit)
        if not text.startswith((",", "}}"), end, limit):
            raise _Malformed(_UNCLOSED if end >= limit else "text after a quoted value")
        return re.sub(r'\\(["\\])', r"\1", quoted[1]), quoted.span(), end, True
    end = _UNQUOTED_RE.match(text, pos, limit).end()  # type: ignore[union-attr]
    if not text.startswith((",", "}}"), end, limit):
        raise _Malformed(_UNCLOSED)
    value = text[pos:end].strip(_WS)
    return value, (pos, pos + len(value)), end, False


def lex_directive(text: str, start: int, limit: int) -> Directive:
    """The directive whose opener (``{{name:``) is at *start* of *text*, which
    may extend to *limit*, the end of its line (or a marker before it)."""
    opener = OPENER_RE.match(text, start)
    assert opener is not None
    directive = Directive(opener.group(1), None, {}, "", start, limit, "")
    unquoted: list[tuple[str, str]] = []
    problem = ""  # of a directive that is complete (§11.4)
    pos = _skip_ws(text, opener.end(), limit)
    try:
        while not text.startswith("}}", pos, limit):
            named = _PARAM_NAME_RE.match(text, pos, limit)
            param = named.group(0)[:-1] if named else ""
            value, span, pos, quoted = _lex_value(text, named.end() if named else pos, limit)
            if not value and not quoted:
                if not named:
                    raise _Malformed("empty argument")
                problem = problem or f"parameter '{param}' has no value; an empty one is written {param}=\"\""
            if value and not quoted:
                unquoted.append((param, value))
            if named:
                if param in directive.params:
                    problem = problem or f"parameter '{param}' is given more than once"
                directive.params.setdefault(param, value)
                directive.param_spans.setdefault(param, span)
            elif directive.params:
                problem = problem or "a value after a named parameter; a value that holds a comma needs quotes"
            elif directive.positional is not None:
                problem = problem or "more than one value; a value that holds a comma needs quotes"
            else:
                directive.positional, directive.positional_span = value, span
            if text.startswith("}}", pos, limit):
                break
            pos = _skip_ws(text, pos + 1, limit)  # past the comma
            if text.startswith("}}", pos, limit):
                raise _Malformed("empty argument")
        directive.end = pos + 2
        if problem:
            raise _Malformed(problem, pos + 2)
    except _Malformed as exc:
        end = limit if exc.end is None else exc.end
        source = text[start:end].rstrip()
        return Directive(opener.group(1), None, {}, str(exc), start, end, source)
    directive.source = text[start:directive.end]
    directive.unquoted = tuple(unquoted)
    return directive


def is_escaped(text: str, pos: int) -> bool:
    """True if the brace at *pos* is backslash-escaped (§11.4): preceded by an
    odd number of backslashes, as ``\\\\`` is itself a literal backslash."""
    backslashes = 0
    while pos - backslashes > 0 and text[pos - backslashes - 1] == "\\":
        backslashes += 1
    return backslashes % 2 == 1


def iter_directives(text: str) -> Iterator[Directive]:
    """Yield every directive in *text*, the text of one paragraph or table
    cell, in order, well-formed or malformed: where §11.4 recognizes them, so
    not in a code span, a comment or a link's address."""
    from .inline import scan  # inline builds on this module

    return iter(scan(text).directives)


def format_value(value: str, *, positional: bool = False) -> str:
    """Spell *value* as directive source, quoting it only where §11.3 must.

    The inverse of the lexer: ``iter_directives`` decodes the result back to
    *value*. Raises ``ValueError`` for a line break, which no directive value
    can hold.
    """
    if "\n" in value or "\r" in value:
        raise ValueError(f"A directive value cannot contain a line break (§11.3): {value!r}")
    needs_quotes = (
        not value
        or "{{" in value
        or "," in value
        or "}" in value
        or value.startswith('"')
        # Unquoted, it would read as an auto-curled quote (value-curly-quote).
        or (value[:1] != "" and value[0] in CURLY_DOUBLE_QUOTES)
        or value != value.strip(_WS)
        or (positional and _PARAM_NAME_RE.match(value) is not None)
    )
    if not needs_quotes:
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'

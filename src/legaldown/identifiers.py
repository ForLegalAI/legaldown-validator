"""The identifier format (§5.2) and the automatic identifier of a text (§5.3)."""
from __future__ import annotations

import re
import unicodedata

from .markdown import strip_comments

IDENTIFIER_RE = re.compile(r"[a-z][a-z0-9-]*")

# The §5.3 transliteration table, exhaustive: exactly these mappings.
_TRANSLITERATION = str.maketrans({
    "ß": "ss", "ẞ": "ss", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "ø": "o", "Ø": "o", "đ": "d", "Đ": "d",
    "ð": "d", "Ð": "d", "þ": "th", "Þ": "th", "ł": "l", "Ł": "l", "ħ": "h", "Ħ": "h", "ı": "i",
})


def is_identifier(text: str) -> bool:
    """True if *text* follows the identifier format (§5.2)."""
    return IDENTIFIER_RE.fullmatch(text) is not None


def generate_identifier(value: str, fallback: str = "section") -> tuple[str, bool]:
    """The identifier §5.3 generates from heading or term text *value*
    (without its marker), or *fallback* when the text yields none,
    and whether a letter or digit without an
    ASCII form, such as Cyrillic or CJK text, was dropped: the identifier
    then lost information, and an explicit one is recommended.

    Deterministic, so that every conformant implementation generates the
    same identifier. Comments are not part of the text (§8.6).
    """
    decomposed = unicodedata.normalize("NFKD", strip_comments(value or ""))
    text = "".join(c for c in decomposed if unicodedata.category(c) != "Mn").translate(_TRANSLITERATION)
    lossy = any(not c.isascii() and unicodedata.category(c)[0] in "LN" for c in text)
    text = "".join(c for c in text if c.isascii()).lower()
    text = re.sub(r"[^a-z0-9-]", "", re.sub(r"[ \t_]", "-", text))
    text = re.sub(r"-{2,}", "-", text).strip("-")[:64].rstrip("-")
    if not text:
        return fallback, lossy
    # The prefix is exempt from the 64-character maximum (step 13).
    return (text if text[0].isalpha() else f"section-{text}"), lossy


def slugify_identifier(value: str, fallback: str = "section") -> str:
    """``generate_identifier`` without its warning."""
    return generate_identifier(value, fallback)[0]

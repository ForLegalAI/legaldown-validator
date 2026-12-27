"""The values of §10: numbers, dates, amounts, durations, and the text that a
blank may be filled with (§T7.1)."""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from .directives import OPENER_RE
from .inline import is_word_space

NUMBER_RE = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")

#: The units of a duration (§10.5), in the singular, shortest first.
DURATION_UNITS: tuple[str, ...] = ("second", "minute", "hour", "day", "week", "month", "year")
VALID_DURATION_UNITS: frozenset[str] = frozenset(word for unit in DURATION_UNITS for word in (unit, unit + "s"))
#: The unit codes of version 0.2 and the word each is now (§16.13).
OLD_DURATION_UNITS: dict[str, str] = {
    "S": "seconds", "MIN": "minutes", "H": "hours", "D": "days", "W": "weeks", "MO": "months", "Y": "years",
}

# The recognized codes (§10.3): ISO 4217 List One, currencies and funds, precious
# metals and the like included, without XTS and XXX, which name no currency.
KNOWN_CURRENCIES: frozenset[str] = frozenset("""
    AED AFN ALL AMD AOA ARS AUD AWG AZN BAM BBD BDT BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD CAD CDF
    CHE CHF CHW CLF CLP CNY COP COU CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP
    GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT
    LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN NIO NOK NPR
    NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN
    SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW UZS VED VES VND VUV WST XAD
    XAF XAG XAU XBA XBB XBC XBD XCD XCG XDR XOF XPD XPF XPT XSU XUA YER ZAR ZMW ZWG
""".split())  # noqa: SIM905
# Those whose minor unit has three decimals or more, or that have none on that list.
_NOT_TWO_DECIMALS: frozenset[str] = frozenset("""
    BHD IQD JOD KWD LYD OMR TND CLF UYW XAD XAG XAU XBA XBB XBC XBD XDR XPD XPT XSU XUA
""".split())  # noqa: SIM905
_CODE_RE = re.compile(r"[A-Z]{3}")
_AMBIGUOUS_RE = re.compile(r"[1-9][0-9]{0,2}\.[0-9]{3}")

#: What a text answer, a text default and a phrase must not hold (§T7.1).
_REFUSED = frozenset("`<>{}|\u2028\u2029\ufffe\uffff")


def is_number(text: str) -> bool:
    """True for a number as §10.1 writes it: ASCII digits, optionally a point and
    more digits, no leading zero, sign or grouping."""
    return NUMBER_RE.fullmatch(text) is not None


def is_valid_iso_date(value: str) -> bool:
    """Return True if *value* is a valid ``YYYY-MM-DD`` calendar date."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def is_currency_code(text: str) -> bool:
    """True for three capital letters, a recognized code or not."""
    return _CODE_RE.fullmatch(text) is not None


def split_value(value: str) -> tuple[str, str | None]:
    """*value* at its first run of spaces and tabs: what stands before it and
    what follows, None when there is none."""
    head = re.split(r"[ \t]+", value, maxsplit=1)
    return head[0], head[1] if len(head) > 1 else None


def odd_character(value: str) -> str:
    """The name of a character of *value* that is easily overlooked, as a no-break
    space or a space at its end, for a diagnostic (§10.1); ``""`` when there is none."""
    for char in value:
        if char not in " \t" and (is_word_space(char) or unicodedata.category(char) in ("Cf", "Cc")):
            return f"U+{ord(char):04X} {unicodedata.name(char, 'control character').lower()}"
    if value != value.strip(" \t"):
        return "a space at its start or end"
    return ""


def is_amount_ambiguous(number: str, currency: str) -> bool:
    """True for ``12.500 EUR``, whose point may stand between the thousands (§10.3)."""
    return (
        currency in KNOWN_CURRENCIES
        and currency not in _NOT_TWO_DECIMALS
        and _AMBIGUOUS_RE.fullmatch(number) is not None
    )


def money_problem(value: str) -> str:
    """The rule a ``{{money:}}`` value breaks (§10.3, §16.5): money-missing-currency,
    money-invalid-amount, or ``""``."""
    number, currency = split_value(value)
    if not is_number(number):
        return "money-invalid-amount"
    if currency is None:
        return "money-missing-currency"
    return "" if is_currency_code(currency) else "money-invalid-amount"


def duration_problem(value: str) -> str:
    """The rule a ``{{duration:}}`` value breaks (§10.5): duration-invalid-value,
    duration-invalid-unit, or ``""``."""
    number, unit = split_value(value)
    if not is_number(number) or not number.strip("0."):
        return "duration-invalid-value"
    if unit not in VALID_DURATION_UNITS:
        return "duration-invalid-unit"
    return "duration-invalid-value" if "." in number and unit.rstrip("s") in ("month", "year") else ""




def holds_directive(text: str) -> bool:
    """True if *text* holds the beginning of a directive: ``{{``, a name, and ``:``."""
    return OPENER_RE.search(text) is not None


def refused_character(text: str) -> str:
    """The first character of *text* that a text answer or phrase must not hold
    (§T7.1), named for a diagnostic, or ``""``."""
    for char in text:
        if char in _REFUSED or unicodedata.category(char) in ("Cc", "Cs"):
            return f"U+{ord(char):04X}" if not char.isprintable() else f"'{char}'"
    return ""


def text_problem(text: str) -> str:
    """Why *text* is no answer to a text question (§T7.1), or ``""``."""
    if not text:
        return "it is empty"
    if char := refused_character(text):
        return f"it holds the character {char}, which must not be used"
    if any(char == " " or unicodedata.category(char) == "Zs" for char in (text[0], text[-1])):
        return "it begins or ends with a space"
    return ""
